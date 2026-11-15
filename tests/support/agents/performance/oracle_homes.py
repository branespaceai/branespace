"""Canonical prompt homes and cold byte restoration in the owned Oracle container.

The dedicated container is checked before every administrative operation. No
DSN, container name, schema name or filesystem path supplied by a caller can
replace its recorded custody. Credentials are private fixture inputs only.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from unittest import TestCase
from uuid import uuid4

from . import oracle
from .budgets import SCENARIOS, sample_counts
from .fixture import execute, initialize, model_server, mounted
from .homes import FixedHomes


def _container(directory):
    return oracle.inspect_owned(directory)["container_id"]


def _inside(directory, arguments, *, input=None, timeout=180):
    result = subprocess.run(
        ["docker", "exec", "-i", _container(directory), *arguments],
        input=input,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        diagnostic = dict(
            exit_code=result.returncode,
            oracle_codes=sorted(set(re.findall(r"ORA-\d{5}", result.stdout + result.stderr))),
        )
        path = Path(directory) / ("native-failure-" + uuid4().hex + ".json")
        oracle._write(path, json.dumps(diagnostic))
        raise RuntimeError("Owned Oracle fixture operation failed; see " + path.name + ".")
    return result.stdout


def _sql(directory, commands):
    return _inside(
        directory,
        ["sqlplus", "-s", "/", "as", "sysdba"],
        input=("WHENEVER SQLERROR EXIT FAILURE\n" + commands + "\nEXIT\n"),
    )


def snapshot(directory, scale, *, restore=False, artifact=None):
    if scale not in {"small", "large"}:
        raise ValueError("Unknown Oracle snapshot.")
    if artifact is not None and (type(artifact) is not str or re.fullmatch(r"[0-9a-f]{64}", artifact) is None):
        raise ValueError("Oracle prepared snapshot requires an exact artifact.")
    # Both paths are literals owned inside this disposable container. Copies
    # happen only after Oracle acknowledges a clean shutdown, never live files.
    _sql(directory, "SHUTDOWN IMMEDIATE;")
    target = "/opt/oracle/prompt-snapshots/" + (
        "prepared/" + artifact + "/" if artifact is not None else ""
    ) + scale
    try:
        if restore:
            command = (
                f"test -f {target}/SHA256SUMS && cd {target}/data && sha256sum -c ../SHA256SUMS >/dev/null "
                "&& find /opt/oracle/oradata -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + "
                f"&& cp -a --reflink=auto {target}/data/. /opt/oracle/oradata/ "
                f"&& cd /opt/oracle/oradata && sha256sum -c {target}/SHA256SUMS >/dev/null"
            )
        else:
            command = (
                f"test ! -e {target} && mkdir -p {target}/data "
                f"&& cp -a --reflink=auto /opt/oracle/oradata/. {target}/data/ "
                f"&& cd {target}/data && find . -type f -print0 | sort -z | xargs -0 sha256sum > ../SHA256SUMS"
            )
        _inside(directory, ["bash", "-c", command], timeout=600)
        digest = _inside(directory, ["sha256sum", target + "/SHA256SUMS"]).split()[0]
    finally:
        _sql(directory, "STARTUP;\nALTER PLUGGABLE DATABASE ALL OPEN;")
    return digest


@contextmanager
def credentials(root, directory):
    oracle.inspect_owned(directory)
    values = json.loads((Path(root) / "credentials.json").read_text())
    names = ("BRANE_PROMPT_ORACLE_OPERATOR", "BRANE_PROMPT_ORACLE_RUNTIME")
    before = {name: os.environ.get(name) for name in names}
    try:
        for name, value in zip(names, (values["operator"], values["runtime"]), strict=True):
            os.environ[name] = value
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _create_roles(root, directory):
    from tests.support.substrate.oracle import OracleFixture

    environment = oracle.test_environment(directory)
    os.environ["BRANESPACE_TEST_ORACLE_FIXTURE"] = environment["BRANESPACE_TEST_ORACLE_FIXTURE"]

    class SeedRoles(OracleFixture, TestCase):
        initialize_storage = False

    SeedRoles.setUpClass()
    # The container owns these users until disposal. No native home instance is
    # eligible and no schema is dropped or created outside this recorded owner.
    with SeedRoles.admin() as connection, connection.cursor() as cursor:
        for user in SeedRoles.created_users:
            cursor.execute(f"ALTER USER {user} QUOTA UNLIMITED ON USERS")
    oracle._write(
        Path(root) / "credentials.json",
        json.dumps(
            {"operator": SeedRoles.owner.password(), "runtime": SeedRoles.runtime.password()}
        ),
    )
    target = dict(
        host="127.0.0.1",
        port=SeedRoles.native["port"],
        service_name="FREEPDB1",
        namespace=SeedRoles.owner.namespace,
        operator_user=SeedRoles.owner.user,
        runtime_user=SeedRoles.runtime.user,
        operator_secret_ref="env:BRANE_PROMPT_ORACLE_OPERATOR",
        runtime_secret_ref="env:BRANE_PROMPT_ORACLE_RUNTIME",
        transport="local-tcp",
    )
    oracle._write(Path(root) / "destination.json", json.dumps(target, sort_keys=True, separators=(",", ":")) + "\n")
    return target


def _counts(session):
    from branespace.data_layer.oracle.database.statements import row

    return {
        table: int(row(session._connection, "SELECT COUNT(*) AS total FROM " + table)["total"])
        for table in ("events", "jobs", "runs", "moves", "branes", "relations")
    }


def _grow(home, targets):
    """Use canonical writers; pad unrelated records to the fixed SQLite sizes."""
    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.kernel.domain.substrate.branes import RelationParticipant
    from branespace.kernel.services.branes.service import BraneRegistryService
    from branespace.kernel.services.extensions.runtime.service import RuntimeService

    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            counts = _counts(session)
        with provider.session() as session:
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            with session.transaction() as scope:
                anchor = graph.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="fixture.performance.anchor",
                    actor_id="local.node.operator",
                )
                neighbor = graph.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="fixture.performance.object",
                    actor_id="local.node.operator",
                )
            for kind in ("jobs", "branes", "relations", "events"):
                while counts[kind] < targets[kind]:
                    with session.transaction() as scope:
                        for _ in range(min(500, targets[kind] - counts[kind])):
                            common = dict(scope=scope, actor_id="local.node.operator")
                            if kind == "jobs":
                                job = runtime.create_job_in_current_transaction(
                                    **common,
                                    job_type="fixture.performance.task",
                                    payload={"ordinal": counts[kind]},
                                )
                                runtime.transition_job_in_current_transaction(
                                    **common, job_id=job.id, state="running"
                                )
                                run = runtime.create_run_in_current_transaction(
                                    **common, job_id=job.id
                                )
                                runtime.transition_run_in_current_transaction(
                                    **common, run_id=run.id, state="running"
                                )
                                move = runtime.create_move_in_current_transaction(
                                    **common,
                                    run_id=run.id,
                                    move_type="fixture.performance.move",
                                    payload={},
                                )
                                runtime.transition_move_in_current_transaction(
                                    **common, move_id=move.id, state="running"
                                )
                                runtime.transition_move_in_current_transaction(
                                    **common, move_id=move.id, state="completed"
                                )
                                runtime.transition_run_in_current_transaction(
                                    **common, run_id=run.id, state="completed"
                                )
                                runtime.transition_job_in_current_transaction(
                                    **common, job_id=job.id, state="completed"
                                )
                            elif kind == "branes":
                                graph.create_brane_in_current_transaction(
                                    **common, brane_type="fixture.performance.node"
                                )
                            elif kind == "relations":
                                graph.create_relation_in_current_transaction(
                                    **common,
                                    relation_type="fixture.performance.related",
                                    participants=(
                                        RelationParticipant("source", "brane", anchor.id, 1),
                                        RelationParticipant("target", "brane", neighbor.id, 2),
                                    ),
                                )
                            else:
                                session.events.append(
                                    event_type="fixture.performance.background",
                                    source="fixture",
                                    actor_id=None,
                                    payload={"ordinal": counts[kind]},
                                )
                            counts[kind] += 1
                    with session.read_snapshot():
                        counts = _counts(session)
        provider.close()
    return counts


def build(root, directory, sqlite_root):
    """Build each dataset once after implementation; freeze all native DB bytes."""
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.bootstrap.home.paths import ensure_home

    from .scenarios import prepare

    homes = FixedHomes.create(root)
    _create_roles(homes.root, directory)
    expected = json.loads((Path(sqlite_root) / "datasets.json").read_text())
    result = {}
    with homes.exclusive(), credentials(root, directory), model_server() as server:

        def initializer(work):
            home = ensure_home(work / ".branespace")
            initialize_selected_core(
                home, engine="oracle", destination=homes.root / "destination.json"
            )
            return home

        metadata = initialize(homes.work, server.server_port, home_initializer=initializer)
        metadata["engine"], metadata["oracle_container"] = "oracle", str(Path(directory).resolve())
        (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        with mounted(homes.work, metadata) as (service, worker, _runtime):
            short = service.create_session(
                command_origin="local.cli",
                authority_scope=f"app_home:{service.app_home}",
                idempotency_key="fixed-short-conversation",
            ).session.session_id

            async def history():
                for conversation, turns in ((metadata["conversation_id"], 200), (short, 20)):
                    for index in range(turns):
                        await execute(
                            service,
                            worker,
                            metadata | {"conversation_id": conversation},
                            key=f"oracle-seed-{conversation}-{index}",
                        )

            asyncio.run(history())
        metadata["short_conversation_id"] = short
        (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        metadata = prepare(homes.work, role_set="full")
        for scale in ("small",):
            counts = _grow(homes.work / metadata["home"], expected[scale]["counts"])
            # Optimizer maintenance belongs only to this owned test schema.
            target = json.loads((homes.root / "destination.json").read_text())
            _sql(
                directory,
                "ALTER SESSION SET CONTAINER=FREEPDB1;\nBEGIN DBMS_STATS.GATHER_SCHEMA_STATS('"
                + target["namespace"]
                + "', options=>'GATHER', estimate_percent=>100); END;\n/",
            )
            db_digest = snapshot(directory, scale)
            result[scale] = dict(
                counts=counts, database_sha256=db_digest, input_sha256=homes.capture(scale)
            )
            if scale == "small":
                (homes.work / "case.json").write_text(
                    json.dumps(metadata | {"conversation_id": short}) + "\n"
                )
                result["short"] = dict(result[scale], input_sha256=homes.capture("short"))
                (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        (homes.root / "datasets.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def prepare_source(root, directory):
    """Upgrade the immutable seed once; never reseed conversation history."""
    from branespace.app.runtime.storage.maintenance import maintain_selected_core
    from branespace.app.runtime.storage.selection import admitted_provider

    homes = FixedHomes(root)
    original = json.loads((homes.root / "datasets.json").read_text())
    admitted_provider.cache_clear()
    artifact = admitted_provider(engine="oracle").artifact_digest
    with homes.exclusive(), credentials(root, directory):
        homes.restore("small")
        if snapshot(directory, "small", restore=True) != original["small"]["database_sha256"]:
            raise RuntimeError("The original Oracle seed changed.")
        metadata = json.loads((homes.work / "case.json").read_text())
        maintain_selected_core(homes.work / metadata["home"])
        digest = snapshot(directory, "small", artifact=artifact)
        result = {}
        for scale, conversation in (("small", metadata["conversation_id"]),
                                     ("short", metadata["short_conversation_id"])):
            (homes.work / "case.json").write_text(json.dumps(metadata | {"conversation_id": conversation}) + "\n")
            result[scale] = original[scale] | dict(
                source_artifact=artifact, database_sha256=digest,
                input_sha256=homes.capture(scale, artifact=artifact),
                seed_database_sha256=original[scale]["database_sha256"],
            )
        (homes.root / "prepared-datasets.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def measure_matrix(root, directory, sqlite_results, output):
    from .runner import await_catalog_expiry

    homes, output = FixedHomes(root), Path(output)
    output.mkdir(parents=True, exist_ok=False)
    prepared = homes.root / "prepared-datasets.json"
    expected = json.loads((prepared if prepared.exists() else homes.root / "datasets.json").read_text())
    failures, measured = [], {}
    with homes.exclusive(), credentials(root, directory):
        for scale in ("small", "short"):
            for scenario in SCENARIOS:
                key, samples = f"{scale}-{scenario}", []
                for index in range(3):
                    artifact = expected[scale].get("source_artifact")
                    restored = homes.restore(scale, artifact=artifact)
                    digest = snapshot(
                        directory, "small" if scale == "short" else scale, restore=True, artifact=artifact
                    )
                    if digest != expected[scale]["database_sha256"]:
                        raise RuntimeError("Oracle snapshot bytes changed.")
                    catalog_state = "restored" if scenario in ("fixed_tools", "routed_mcp") else "fresh"
                    await_catalog_expiry(homes.work, catalog_state)
                    command = [
                            sys.executable,
                            "-m",
                            "tools.development.prompt_stage_rehearsal",
                            "child",
                            str(homes.root),
                            "--scenario",
                            scenario,
                            "--entrypoint",
                            "queued",
                            "--catalog-state",
                            catalog_state,
                            "--role-set",
                            "full",
                            "--prompts", "2",
                        ]
                    try:
                        child = subprocess.run(
                            command, capture_output=True, text=True, timeout=180,
                        )
                    except subprocess.TimeoutExpired as error:
                        captured = []
                        for value in (error.stdout, error.stderr):
                            if value:
                                captured.append(value.decode(errors="replace")
                                                if isinstance(value, bytes) else value)
                        (output / f"{key}-{index}.log").write_text("\n".join(captured))
                        failures.append(f"{key} sample {index}: exceeded 180-second bound")
                        continue
                    if child.returncode:
                        (output / f"{key}-{index}.log").write_text(child.stdout + child.stderr)
                        failures.append(
                            f"{key} sample {index}: failed; private diagnostic retained"
                        )
                        continue
                    samples.append(
                        json.loads(child.stdout)
                        | restored
                        | {"sample": index, "database_sha256": digest}
                        | ({} if artifact is None else {"source_artifact": artifact})
                    )
                (output / (key + ".json")).write_text(json.dumps(samples, indent=2) + "\n")
                if len(samples) == 3:
                    value = median(sample_counts(sample)["local_send_ms"] for sample in samples)
                    reference = Path(sqlite_results) / (key + ".json")
                    sqlite = json.loads(reference.read_text()) if reference.exists() else []
                    if len(sqlite) != 3:
                        measured[key] = dict(local_send_ms=value, maximum_ms=None)
                        failures.append(f"{key}: SQLite reference requires three completed samples")
                        continue
                    comparison = compare_pair(samples, sqlite)
                    measured[key] = comparison
                    if comparison["warm_ratio"] > 2:
                        failures.append(f"{key}: warm ratio {comparison['warm_ratio']:.3f} > 2")
    result = dict(measured=measured, failures=failures)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def compare_pair(oracle, sqlite):
    """Cold budgets stay unchanged; the engine ratio uses the second prompt."""
    if any(len(values) != 3 for values in (oracle, sqlite)):
        raise ValueError("Engine comparison needs three completed pairs per engine.")
    if any(sample.get("state") != "completed"
           or sample.get("second_prompt", {}).get("state") != "completed"
           for values in (oracle, sqlite) for sample in values):
        raise ValueError("Engine comparison cannot substitute a cold or missing warm sample.")
    result = {}
    for engine, values in (("oracle", oracle), ("sqlite", sqlite)):
        for prompt, key in (("cold", None), ("warm", "second_prompt")):
            counts = [sample_counts(sample if key is None else sample[key]) for sample in values]
            for metric in ("local_send_ms", "local_final_ms"):
                result[f"{engine}_{prompt}_{metric}"] = median(row[metric] for row in counts)
    for prompt in ("cold", "warm"):
        result[prompt + "_ratio"] = (result[f"oracle_{prompt}_local_send_ms"]
                                     / result[f"sqlite_{prompt}_local_send_ms"])
    result["maximum_ms"] = result["sqlite_warm_local_send_ms"] * 2
    return result


def ledger(home, *, after=None, plans=None):
    """Content-free markers through the real selected native session."""
    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.data_layer.oracle.database.statements import rows

    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        try:
            with provider.session(readonly=True) as session, session.read_snapshot():
                if after is None:
                    return session.events.head_sequence()
                milestones = [
                    dict(
                        event_type=row["event_type"],
                        created_at=row["created_at"],
                        job_terminal=bool(row["job_terminal"]),
                    )
                    for row in rows(
                        session._connection,
                        "SELECT event_type,created_at,CASE WHEN event_type='kernel.job.state_changed' "
                        "AND JSON_VALUE(payload_json,'$.to_state') IN ('completed','failed','cancelled') "
                        "THEN 1 ELSE 0 END AS job_terminal FROM events WHERE sequence>:after ORDER BY sequence",
                        {"after": after},
                    )
                ]
        finally:
            provider.close()
    # Native execution coverage is complete; plans use a separate fixture-only
    # operator connection after the timed workers have stopped.
    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.destination import OracleCoreDestination

    root = Path(home).parent.parent
    # This is the ordinary setup input, not the canonical settled descriptor.
    # The adapter validates the same non-secret coordinates before connecting.
    target = OracleCoreDestination(**json.loads((root / "destination.json").read_bytes()))
    with open_connection(target.operator(default_secret_vault_registry())) as connection:
        query_plans = plans.explain_oracle(connection)
    return milestones, query_plans
