"""Build two canonical writer-created datasets with identical measured history."""

import asyncio
import json
from contextlib import closing

from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.agents.performance.fixture import execute, initialize, model_server, mounted
from tests.support.agents.performance.homes import FixedHomes


def grow(home, *, events, jobs, progress):
    """Use storage writers and canonical services; never insert fabricated SQL rows."""
    with closing(connect_existing_database(database_path(home))) as connection:
        event_store, runtime = SQLiteEventStore(connection), SQLiteRuntimeStore(connection)
        transactions = SQLiteUnitOfWork(connection)
        runtime_service = RuntimeService(
            runtime=runtime, events=event_store, transactions=transactions
        )
        graph = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=event_store,
            transactions=transactions,
        )
        count = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        while count < jobs:
            with transactions.transaction() as scope:
                for _ in range(min(100, jobs - count)):
                    common = dict(scope=scope, actor_id="local.node.operator")
                    job = runtime_service.create_job_in_current_transaction(
                        **common, job_type="fixture.performance.task", payload={"ordinal": count}
                    )
                    runtime_service.transition_job_in_current_transaction(
                        **common, job_id=job.id, state="running"
                    )
                    run = runtime_service.create_run_in_current_transaction(**common, job_id=job.id)
                    runtime_service.transition_run_in_current_transaction(
                        **common, run_id=run.id, state="running"
                    )
                    move = runtime_service.create_move_in_current_transaction(
                        **common, run_id=run.id, move_type="fixture.performance.step", payload={}
                    )
                    runtime_service.transition_move_in_current_transaction(
                        **common, move_id=move.id, state="running"
                    )
                    runtime_service.transition_move_in_current_transaction(
                        **common, move_id=move.id, state="completed"
                    )
                    runtime_service.transition_run_in_current_transaction(
                        **common, run_id=run.id, state="completed"
                    )
                    runtime_service.transition_job_in_current_transaction(
                        **common, job_id=job.id, state="completed"
                    )
                    count += 1
        count = event_store.head_sequence()
        anchor = graph.create_brane(
            brane_type="fixture.performance.anchor", actor_id="local.node.operator"
        )
        while count < events:
            with transactions.transaction() as scope:
                for _ in range(min(250, (events - count + 1) // 2)):
                    node = graph.create_brane_in_current_transaction(
                        scope=scope,
                        brane_type="fixture.performance.object",
                        actor_id="local.node.operator",
                    )
                    graph.create_relation_in_current_transaction(
                        scope=scope,
                        relation_type="fixture.performance.related",
                        actor_id="local.node.operator",
                        participants=(
                            RelationParticipant("source", "brane", anchor.id, 1),
                            RelationParticipant("target", "brane", node.id, 2),
                        ),
                    )
                    count += 2
            if count % 10000 < 500:
                progress(dict(stage="seed_background", events=count, target=events))
        counts = {
            table: connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
            for table in ("events", "jobs", "runs", "moves", "branes", "relations")
        }
        return counts


def pad_events(home, *, events, progress):
    """Pad unrelated ledger history through its writer, without artificial Jobs.

    Graph/runtime growth is already supplied by grow(). These inert fixture
    facts make the total event count exactly comparable when the common
    200-turn conversation itself exceeds the requested small-home floor.
    """
    with closing(connect_existing_database(database_path(home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteEventStore(connection)
        count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        while count < events:
            with transactions.transaction():
                for index in range(count, min(count + 2000, events)):
                    store.append(
                        event_type="fixture.performance.background",
                        source="fixture",
                        actor_id=None,
                        payload={"ordinal": index},
                    )
                    count += 1
            if count % 100_000 < 2000 or count == events:
                progress(dict(stage="seed_unrelated_events", events=count, target=events))
        return {
            table: connection.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
            for table in ("events", "jobs", "runs", "moves", "branes", "relations")
        }


def build(
    root, *, history_turns=200, small_events=30_000, small_jobs=300, factor=10, progress=print
):
    homes = FixedHomes.create(root)
    with homes.exclusive(), model_server() as server:
        metadata = initialize(homes.work, server.server_port)
        with mounted(homes.work) as (service, worker, runtime):

            async def history():
                for index in range(history_turns):
                    await execute(service, worker, metadata, key=f"seed-history-{index}")
                    if (index + 1) % 20 == 0 or index + 1 == history_turns:
                        progress(dict(stage="seed_history", turns=index + 1, target=history_turns))

            asyncio.run(history())
        manifest = {}
        target_events = small_events
        for scale, multiplier in (("small", 1), ("large", factor)):
            counts = grow(
                homes.work / metadata["home"],
                events=small_events * multiplier,
                jobs=small_jobs * multiplier,
                progress=progress,
            )
            if counts["events"] < target_events * multiplier:
                counts = pad_events(
                    homes.work / metadata["home"],
                    events=target_events * multiplier,
                    progress=progress,
                )
            manifest[scale] = dict(
                counts=counts, history_turns=history_turns, input_sha256=homes.capture(scale)
            )
            if scale == "small":
                # A real 200-turn history can itself exceed the requested floor.
                # Scale from actual canonical input, never label 3x as 10x.
                target_events, small_jobs = counts["events"], counts["jobs"]
        (homes.root / "datasets.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def add_short_history(root, *, progress=print):
    """Freeze 20/200 targets over identical small-home database bytes.

    Original seeds remain intact. Both sized homes gain a separate canonical
    20-turn conversation through ordinary acceptance/claim/completion. The short
    variant changes only the chosen conversation in case.json.
    """
    from branespace.app.runtime.storage.maintenance import maintain_selected_core

    homes = FixedHomes(root)
    result = {}
    with homes.exclusive(), model_server() as server:
        for scale in ("small", "large"):
            if (homes.root / "length-seeds" / scale / "manifest.json").exists():
                result[scale] = homes.identity(scale)
                if (
                    scale == "small"
                    and not (homes.root / "length-seeds" / "short" / "manifest.json").exists()
                ):
                    homes.restore(scale)
                    metadata = json.loads((homes.work / "case.json").read_text())
                    metadata["conversation_id"] = metadata["short_conversation_id"]
                    (homes.work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
                    result["short"] = homes.capture("short", length_seed=True)
                continue
            homes.restore(scale)
            metadata = json.loads((homes.work / "case.json").read_text())
            home = homes.work / metadata["home"]
            maintain_selected_core(home)
            (homes.work / "transport.json").write_text(
                json.dumps({"port": server.server_port}) + "\n"
            )
            metadata["model_port"] = server.server_port
            with mounted(homes.work, metadata) as (service, worker, _runtime):
                short = service.create_session(
                    command_origin="local.cli",
                    authority_scope=f"app_home:{home}",
                    idempotency_key="fixed-short-conversation",
                ).session.session_id
                short_metadata = metadata | {"conversation_id": short}

                async def history(short_metadata=short_metadata):
                    for index in range(20):
                        await execute(service, worker, short_metadata, key=f"seed-short-{index}")

                asyncio.run(history())
            metadata["short_conversation_id"] = short
            (homes.work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
            result[scale] = homes.capture(scale, length_seed=True)
            if scale == "small":
                metadata["conversation_id"] = short
                (homes.work / "case.json").write_text(json.dumps(metadata, indent=2) + "\n")
                result["short"] = homes.capture("short", length_seed=True)
            progress(dict(stage="seed_short", scale=scale, turns=20))
        (homes.root / "length-datasets.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
