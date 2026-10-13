from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import branespace.app.services.memory.operation_contracts.active_generation_pin_values as pin_values
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory import memory_operations as memory_contracts
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from tests.support.memory.providers import plugin as pin_fixtures

_PROMPT_SENTINEL = "private semantic generation prompt 3e8c"
_RECALLED_SENTINEL = "private semantic generation recall 3e8c"
_FIRST_GENERATION_PIN = "fixture-private-first-generation-3e8c"


@dataclass(frozen=True, slots=True)
class _Fixture:
    base: pin_fixtures._Fixture
    mode_path: Path
    retained_database_key: str
    retained_generation_key: str

    @property
    def app_home(self) -> Path:
        return self.base.app_home

    @property
    def source_root(self) -> Path:
        return self.base.source_root


def _build_fixture(root: Path) -> _Fixture:
    mode_path = root / "semantic-mode.txt"
    mode_path.write_text("must_not_run\n", encoding="utf-8")
    handler_log = root / "memory-handlers.log"
    retained_database_key = f"_branespace_semantic_database_{uuid4().hex}"
    retained_generation_key = f"_branespace_semantic_generation_{uuid4().hex}"
    runtime_source = _semantic_memory_runtime_source(
        mode_path=mode_path,
        handler_log=handler_log,
        retained_database_key=retained_database_key,
        retained_generation_key=retained_generation_key,
    )
    with patch.object(
        pin_fixtures,
        "_memory_runtime_source",
        return_value=runtime_source,
    ):
        base = pin_fixtures._build_fixture(root)
    return _Fixture(
        base=base,
        mode_path=mode_path,
        retained_database_key=retained_database_key,
        retained_generation_key=retained_generation_key,
    )


def _grant_recall(fixture: _Fixture, materialized: Any) -> None:
    grant_memory_recall_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
        selection=materialized.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _grant_observe(fixture: _Fixture, materialized: Any) -> None:
    grant_memory_observe_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.CALLER_PLUGIN_ID,
        selection=materialized.participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _grant_embedding(fixture: _Fixture) -> None:
    grant_model_embedding_authority(
        storage_provider=select_core_storage(fixture.app_home).conversation_storage(),
        home=fixture.app_home,
        caller_plugin_id=pin_fixtures.MEMORY_PLUGIN_ID,
        provider_id=pin_fixtures.EMBEDDING_PROVIDER_ID,
        model_id=pin_fixtures.EMBEDDING_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
        actor_id="test-user",
    )


def _set_mode(fixture: _Fixture, mode: str) -> None:
    fixture.mode_path.write_text(mode + "\n", encoding="utf-8")


def _handler_calls(fixture: _Fixture) -> tuple[dict[str, Any], ...]:
    path = fixture.base.memory_handler_log
    if not path.exists():
        return ()
    return tuple(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line)


def _only_handler_call(fixture: _Fixture) -> dict[str, Any]:
    calls = _handler_calls(fixture)
    if len(calls) != 1:
        raise AssertionError(f"expected one handler call, got {len(calls)}")
    return calls[0]


def _model_calls(fixture: _Fixture) -> tuple[str, ...]:
    path = fixture.base.model_handler_log
    if not path.exists():
        return ()
    return tuple(line for line in path.read_text(encoding="utf-8").splitlines() if line)


def _memory_events(fixture: _Fixture):
    return read_events_by_type(
        database_path(fixture.app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
    )


def _semantic_memory_runtime_source(
    *,
    mode_path: Path,
    handler_log: Path,
    retained_database_key: str,
    retained_generation_key: str,
) -> str:
    return f'''from __future__ import annotations

import builtins
import json

MODE_PATH = {str(mode_path)!r}
HANDLER_LOG = {str(handler_log)!r}
RETAINED_DATABASE_KEY = {retained_database_key!r}
RETAINED_GENERATION_KEY = {retained_generation_key!r}
RETAINED_CONTEXT = None
RETAINED_DATABASE = None


class FixtureSemanticInterrupt(BaseException):
    pass


def _append_log(payload):
    with open(HANDLER_LOG, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, sort_keys=True) + "\\n")


def _row(database, memory_scope_id):
    return database.fetch_one(
        """
        SELECT generation_pin,
               embedding_provider_id,
               embedding_model_id,
               vector_space_schema_id,
               vector_space_digest
        FROM active_generations
        WHERE memory_scope_id = ?
        """.strip(),
        (memory_scope_id,),
    )


def _confirm_current(generation, row):
    generation.confirm_current(
        generation_pin=None if row is None else row[0],
        embedding_provider_id=None if row is None else row[1],
        embedding_model_id=None if row is None else row[2],
        vector_space_schema_id=None if row is None else row[3],
        vector_space_digest=None if row is None else row[4],
    )


def _confirm_established(generation, *, generation_pin, embedding, revision):
    vector_space = embedding.vector_space
    generation.confirm_established(
        generation_pin=generation_pin,
        embedding_provider_id=vector_space.payload["provider_id"],
        embedding_model_id=vector_space.payload["model_id"],
        vector_space_schema_id=vector_space.payload["schema_id"],
        vector_space_digest=vector_space.digest,
        desired_embedding_settings_revision=revision,
    )


def handle_recall(_request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    generation = context.embedding_generation
    phases = []
    call = {{
        "operation": "recall",
        "mode": mode,
        "generation_state": generation.state,
        "desired_embedding_settings_revision": (
            generation.desired_embedding_settings_revision
        ),
        "phases": phases,
    }}
    setattr(builtins, RETAINED_GENERATION_KEY, generation)
    setattr(builtins, RETAINED_DATABASE_KEY, context.provider_database)

    if mode == "active_recall_base_exception":
        phases.append("base_exception")
        _append_log(call)
        raise FixtureSemanticInterrupt("fixture semantic interrupt")

    if mode == "active_recall_mismatch_caught":
        def mismatch(database):
            row = _row(database, context.memory_scope_id)
            generation.confirm_current(
                generation_pin="wrong-generation-pin",
                embedding_provider_id=row[1],
                embedding_model_id=row[2],
                vector_space_schema_id=row[3],
                vector_space_digest=row[4],
            )

        try:
            context.provider_database.with_transaction(mismatch)
        except Exception:
            phases.append("mismatch_caught")
        _append_log(call)
        return {{"schema_version": 1, "items": []}}

    row = context.provider_database.with_transaction(
        lambda database: (
            _confirm_current(generation, _row(database, context.memory_scope_id)),
            _row(database, context.memory_scope_id),
        )[1]
    )
    phases.append("confirmed_before_embedding")
    context.embed_query()
    phases.append("embedded")
    row = context.provider_database.with_transaction(
        lambda database: (
            _confirm_current(generation, _row(database, context.memory_scope_id)),
            _row(database, context.memory_scope_id),
        )[1]
    )
    if row is None:
        raise RuntimeError("active generation disappeared")
    phases.append("confirmed_before_reveal")
    _append_log(call)
    return {{
        "schema_version": 1,
        "items": [{{"text": {_RECALLED_SENTINEL!r}}}],
    }}


def handle_observe(_request, context):
    with open(MODE_PATH, encoding="utf-8") as stream:
        mode = stream.read().strip()
    generation = context.embedding_generation
    revision = generation.desired_embedding_settings_revision
    phases = []
    call = {{
        "operation": "observe",
        "mode": mode,
        "generation_state": generation.state,
        "desired_embedding_settings_revision": revision,
        "phases": phases,
    }}
    setattr(builtins, RETAINED_GENERATION_KEY, generation)
    setattr(builtins, RETAINED_DATABASE_KEY, context.provider_database)

    if mode == "empty_observe_decline":
        def confirm_and_decline(database):
            _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
            return database.execute(
                "UPDATE active_generations SET generation_pin = generation_pin "
                "WHERE memory_scope_id = ?",
                (context.memory_scope_id,),
            )

        call["decline_write_row_count"] = (
            context.provider_database.with_transaction(confirm_and_decline)
        )
        phases.append("confirmed_empty_decline_write")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "declined"}}

    if mode == "empty_observe_establish":
        context.provider_database.with_transaction(
            lambda database: _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
        )
        phases.append("confirmed_empty")
        embedding = context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
        phases.append("embedded")

        def establish(database):
            _confirm_established(
                generation,
                generation_pin={_FIRST_GENERATION_PIN!r},
                embedding=embedding,
                revision=revision,
            )
            database.execute(
                "INSERT INTO active_generations ("
                "memory_scope_id, generation_pin, embedding_provider_id, "
                "embedding_model_id, vector_space_schema_id, vector_space_digest"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                (
                    context.memory_scope_id,
                    {_FIRST_GENERATION_PIN!r},
                    embedding.vector_space.payload["provider_id"],
                    embedding.vector_space.payload["model_id"],
                    embedding.vector_space.payload["schema_id"],
                    embedding.vector_space.digest,
                ),
            )

        context.provider_database.with_transaction(establish)
        phases.append("established")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    if mode == "active_observe_stale_after_retention":
        context.provider_database.with_transaction(
            lambda database: _confirm_current(
                generation,
                _row(database, context.memory_scope_id),
            )
        )
        phases.append("confirmed_before_retention")
        context.infer_retention(text_inputs=({_PROMPT_SENTINEL!r},))
        phases.append("retention_inferred")
        try:
            context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
        except Exception:
            phases.append("stale_embedding_caught")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    def confirm_and_touch(database):
        row = _row(database, context.memory_scope_id)
        _confirm_current(generation, row)
        database.execute(
            "UPDATE active_generations SET generation_pin = generation_pin "
            "WHERE memory_scope_id = ?",
            (context.memory_scope_id,),
        )

    context.provider_database.with_transaction(confirm_and_touch)
    phases.append(
        "confirmed_committed_write"
        if mode == "active_observe_mismatch_after_commit"
        else "confirmed_before_embedding"
    )
    context.embed_documents(text_inputs=({_PROMPT_SENTINEL!r},))
    phases.append("embedded")

    if mode == "active_observe_mismatch_after_commit":
        def mismatch(database):
            row = _row(database, context.memory_scope_id)
            generation.confirm_current(
                generation_pin="wrong-generation-pin",
                embedding_provider_id=row[1],
                embedding_model_id=row[2],
                vector_space_schema_id=row[3],
                vector_space_digest=row[4],
            )

        try:
            context.provider_database.with_transaction(mismatch)
        except Exception:
            phases.append("post_write_mismatch_caught")
        _append_log(call)
        return {{"schema_version": 1, "disposition": "retained"}}

    context.provider_database.with_transaction(confirm_and_touch)
    phases.append("confirmed_in_commit")
    _append_log(call)
    return {{"schema_version": 1, "disposition": "retained"}}


def _resolve_pin(query, context):
    global RETAINED_CONTEXT, RETAINED_DATABASE
    database = context.provider_database
    RETAINED_CONTEXT = context
    RETAINED_DATABASE = database
    row = _row(database, query.memory_scope_id)
    if query.memory_scope_id == {pin_fixtures.MALFORMED_SCOPE_ID!r}:
        return {{"schema_id": {pin_values.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r}, "state": "empty"}}
    if query.memory_scope_id == {pin_fixtures.UNAVAILABLE_SCOPE_ID!r}:
        raise RuntimeError("private resolver failure")
    if row is None:
        return {{
            "schema_id": {pin_values.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
            "state": "empty",
            "generation_pin": None,
            "embedding_provider_id": None,
            "embedding_model_id": None,
            "vector_space_schema_id": None,
            "vector_space_digest": None,
        }}
    return {{
        "schema_id": {pin_values.MEMORY_ACTIVE_GENERATION_PIN_RESULT_SCHEMA_ID!r},
        "state": "active",
        "generation_pin": row[0],
        "embedding_provider_id": row[1],
        "embedding_model_id": row[2],
        "vector_space_schema_id": row[3],
        "vector_space_digest": row[4],
    }}


def resolve_observe_pin(query, context):
    return _resolve_pin(query, context)


def resolve_recall_pin(query, context):
    return _resolve_pin(query, context)


def register(context):
    context.provide_capability(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        capability_name={memory_contracts.MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_observe,
    )
    context.declare_provider_contract(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        steward_plugin_id={memory_contracts.MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={memory_contracts.MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={memory_contracts.MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={pin_fixtures.OBSERVE_PROVIDER_ID!r},
        resolver=resolve_observe_pin,
    )
    context.provide_capability(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        capability_name={memory_contracts.MEMORY_RECALL_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle_recall,
    )
    context.declare_provider_contract(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        steward_plugin_id={memory_contracts.MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={memory_contracts.MEMORY_RECALL_CONTRACT_ID!r},
        contract_digest={memory_contracts.MEMORY_RECALL_CONTRACT_DIGEST!r},
    )
    context.declare_memory_active_generation_pin_resolver(
        provider_id={pin_fixtures.RECALL_PROVIDER_ID!r},
        resolver=resolve_recall_pin,
    )
'''
