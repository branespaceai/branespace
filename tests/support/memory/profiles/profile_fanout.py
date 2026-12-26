from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_handoff
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_coordination import _build_join_fixture
from tests.support.memory.profiles.selected_corpus import (
    configure_generation_providers,
    initialize_generations,
    read_items,
    seed_item,
)
from tests.support.memory.providers.provider_database import _grant_exact_authority

_ORIGINAL_PLAN_FIXTURE = profile_fixtures._build_memory_plan_fixture
_ORIGINAL_RUNTIME_SOURCE = plan_fixtures._runtime_source
_ORIGINAL_OUTER_PLUGIN_WRITER = profile_fixtures._write_outer_plugins


def _build_profile_fixture(
    root: Path,
    *,
    recall_count: int,
    observe_count: int,
    no_persistence_observe: bool = False,
    recall_behaviors: dict[int, str] | None = None,
    observe_behaviors: dict[int, str] | None = None,
    agent_runtime_source: str | None = None,
    sequential_contract: bool = False,
):
    recall_modes = {} if recall_behaviors is None else dict(recall_behaviors)
    observe_modes = {} if observe_behaviors is None else dict(observe_behaviors)

    def runtime_source(
        *,
        provider_number: int,
        log_path: Path,
        recall_items: tuple[str, ...] = (),
    ) -> str:
        if recall_items:
            raise ValueError("profile fan-out fixture does not accept static Recall items")
        return _profile_runtime_source(
            provider_number=provider_number,
            log_path=log_path,
            recall_behavior=recall_modes.get(provider_number, "success"),
            observe_behavior=observe_modes.get(provider_number, "success"),
        )

    def write_outer_plugins(source_root: Path) -> None:
        _ORIGINAL_OUTER_PLUGIN_WRITER(source_root)
        if agent_runtime_source is not None:
            (source_root / "memory_profile_agent" / "runtime.py").write_text(
                agent_runtime_source,
                encoding="utf-8",
            )

    def build_memory(root, **kwargs):
        fixture = _ORIGINAL_PLAN_FIXTURE(
            root, configure_fixture_before_activation=configure_generation_providers, **kwargs
        )
        with runtime_result_handoff(fixture.runtime, owned=True):
            initialize_generations(fixture)
            return fixture

    with (
        patch.object(profile_fixtures, "_build_memory_plan_fixture", side_effect=build_memory),
        patch.object(plan_fixtures, "_runtime_source", side_effect=runtime_source),
        patch.object(
            profile_fixtures,
            "_write_outer_plugins",
            side_effect=write_outer_plugins,
        ),
    ):
        return _build_join_fixture(
            root,
            recall_count=recall_count,
            observe_count=observe_count,
            no_persistence_observe=no_persistence_observe,
            with_memory_provider_databases=True,
            sequential_contract=sequential_contract,
        )


def _profile_runtime_source(
    *,
    provider_number: int,
    log_path: Path,
    recall_behavior: str,
    observe_behavior: str,
) -> str:
    source = _ORIGINAL_RUNTIME_SOURCE(
        provider_number=provider_number,
        log_path=log_path,
    )
    updated = source.replace("async def handle_observe", "def handle_observe", 1)
    if updated == source:
        raise AssertionError("Observe handler fixture replacement failed")
    source = updated
    updated = source.replace("async def handle_recall", "def handle_recall", 1)
    if updated == source:
        raise AssertionError("Recall handler fixture replacement failed")
    source = updated

    marker = _marker(provider_number)
    observe_effect = f"""    from branespace.plugin_api.memory.corpus_v1 import MemoryRetainedItem
    import struct

    context.provider_database.with_transaction(lambda database: confirm_generation(context, database))
    embedded = context.embed_documents(text_inputs=({marker!r},))

    def retain(database):
        generation = confirm_generation(context, database)
        receipt = database.reserve()
        return database.retain(
            generation=generation,
            items=(MemoryRetainedItem(
                receipt.identity.observation_id, 1, {marker!r},
                struct.pack("<ffff", *embedded.float_vectors[0]),
            ),),
        )
    context.provider_database.with_transaction(retain)"""
    if observe_behavior == "success":
        observe_body = (
            observe_effect + '\n    return {"schema_version": 1, "disposition": "retained"}'
        )
    elif observe_behavior == "commit_then_raise":
        observe_body = observe_effect + '\n    raise RuntimeError("observe failure")'
    elif observe_behavior == "raise":
        observe_body = '    raise RuntimeError("observe failure")'
    else:
        raise AssertionError("unsupported Observe fixture behavior")
    updated = source.replace(
        '    return {"schema_version": 1, "disposition": "declined"}',
        observe_body,
        1,
    )
    if updated == source:
        raise AssertionError("Observe body fixture replacement failed")
    source = updated

    if recall_behavior in {"success", "signal_after_read"}:
        recall_body = """    context.provider_database.with_transaction(
        lambda database: confirm_generation(context, database)
    )
    context.embed_query()

    def read(database):
        confirm_generation(context, database)
        return database.read_page()
    rows = context.provider_database.with_transaction(read)"""
        if recall_behavior == "signal_after_read":
            signal_path = log_path.with_name("reveal.signal")
            recall_body += f"""\n    with open({str(signal_path)!r}, "w", encoding="utf-8") as stream:
        stream.write("ready\\n")"""
        recall_body += """
    return {
        "schema_version": 1,
        "items": [{"text": row.item.proposition} for row in rows],
    }"""
    elif recall_behavior == "raise":
        recall_body = '    raise RuntimeError("recall failure")'
    else:
        raise AssertionError("unsupported Recall fixture behavior")
    empty_recall_response = repr({"schema_version": 1, "items": []})
    updated = source.replace(f"    return {empty_recall_response}", recall_body, 1)
    if updated == source:
        raise AssertionError("Recall body fixture replacement failed")
    return updated


def _grant_plan_authorities(joined: object) -> None:
    for participant in (
        *joined.recall_admitted.plan.participants,  # type: ignore[attr-defined]
        *joined.observe_admitted.plan.participants,  # type: ignore[attr-defined]
    ):
        _grant_exact_authority(joined, participant)


def _seed_corpus_item(joined: object, plugin_id: str, item: str) -> None:
    seed_item(joined.fixture.memory.app_home, plugin_id, item)


def _read_corpus_items(joined: object, plugin_id: str) -> tuple[str, ...]:
    return read_items(joined.fixture.memory.app_home, plugin_id)


def _memory_events(joined: object):
    return _memory_events_at(
        joined.fixture.memory.app_home,  # type: ignore[attr-defined]
    )


def _memory_events_at(app_home: Path):
    return read_events_by_type(
        database_path(app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
    )


def _marker(provider_number: int) -> str:
    return f"private-memory-provider-{provider_number}-8cb7f"
