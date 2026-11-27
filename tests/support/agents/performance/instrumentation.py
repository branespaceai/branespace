"""Explicit diagnostic boundaries; no wrapper or monkeypatch of production code."""

import http.client
import json
import re
import ssl
import subprocess
from importlib import import_module
from importlib.util import find_spec
from inspect import unwrap
from threading import Condition

from branespace.data_layer.common.transactions.connections.leased_handles import (
    LeaseConnection,
    LeaseCursor,
)
from branespace.data_layer.common.transactions.observations import ContentDecodeMemo
from tests.support.agents.performance.timer import StageTimer

_STAGES = (
    ("tests.support.agents.performance.preparation", "prepare_send", "send_preparation"),
    (
        "branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools",
        "AppFunctionToolPresetEndpoint.get_preset",
        "send_profile_read",
    ),
    (
        "branespace.app.server.features.governance.connections.remote_tools",
        "AppRemoteToolEndpoint.latest_catalog",
        "send_catalog_read",
    ),
    (
        "branespace.app.server.features.governance.connections.remote_tools",
        "AppRemoteToolEndpoint.catalog_grant_requirement",
        "send_catalog_authority",
    ),
    (
        "branespace.app.services.agents.sessions.inputs.service",
        "PendingInputs.enqueue",
        "input_admission",
    ),
    (
        "branespace.app.server.features.agents.agent_sessions.pending_inputs",
        "AppPendingInputEndpoint._dispatch",
        "input_dispatch",
    ),
    (
        "branespace.app.server.features.agents.agent_sessions.routing",
        "AppRoutingSessionEndpoint._serve",
        "routing_turn",
    ),
    (
        "branespace.app.services.agents.sessions.runtime.function_tool_web",
        "FunctionToolWebTurn._serve",
        "function_tool_turn",
    ),
    (
        "branespace.app.server.features.agents.agent_sessions.pending_inputs",
        "AppPendingInputEndpoint._claim_inventory",
        "input_claim",
    ),
    (
        "branespace.app.server.features.agents.agent_sessions.pending_inputs",
        "AppPendingInputEndpoint._settle_owned_handoffs",
        "input_settlement",
    ),
    (
        "branespace.app.services.agents.routing.catalog_readiness",
        "refresh_routed_catalogs",
        "catalog_readiness",
    ),
    (
        "branespace.app.services.governance.connections.catalog.discovery",
        "RemoteCatalogDiscovery.discover_command",
        "catalog_refresh",
    ),
    (
        "branespace.app.server.features.agents.agent_sessions.routing",
        "AppRoutingSessionEndpoint._dispatch",
        "destination_submission",
    ),
    (
        "branespace.app.services.agents.sessions.lifecycle.commands",
        "AgentSessionService.submit_turn",
        "acceptance",
    ),
    (
        "branespace.app.services.agents.sessions.lifecycle.commands",
        "AgentSessionService.claim_next_turn",
        "turn_claim",
    ),
    (
        "branespace.app.services.agents.sessions.lifecycle.commands",
        "AgentSessionService.complete_turn",
        "turn_completion",
    ),
    (
        "branespace.app.services.agents.sessions.lifecycle.completion",
        "complete_sequential_turn",
        "turn_completion",
    ),
    (
        "branespace.app.services.agents.sessions.runtime.function_tool_web",
        "FunctionToolWebTurn.submit",
        "acceptance",
    ),
    (
        "branespace.app.services.agents.sessions.runtime.function_tool_preparation",
        "_prepare_roles.__wrapped__",
        "tool_role_preparation",
    ),
    (
        "branespace.app.services.agents.sessions.lifecycle.submission",
        "submit_function_tool_web_turn",
        "tool_turn_submission",
    ),
    (
        "branespace.app.services.agents.sessions.context.function_tool_context",
        "_prepare_function_tool_turn",
        "tool_turn_context",
    ),
    (
        "branespace.app.services.agents.runs.function_tools.preparation.initial",
        "_prepare_initial_consent",
        "tool_initial_consent",
    ),
    (
        "branespace.app.services.agents.runs.function_tools.preparation.owner",
        "FunctionToolInitialRunOwner._prepare",
        "tool_challenge_preparation",
    ),
    (
        "branespace.app.services.agents.runs.function_tools.preparation.owner",
        "FunctionToolInitialRunOwner._consume",
        "tool_run_creation",
    ),
    (
        "branespace.app.services.agents.runs.function_tools.execution.coordinator",
        "_callbacks",
        "tool_worker_initialization",
    ),
    (
        "branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation",
        "_prepare_sequential_bound_memory",
        "memory_role_preparation",
    ),
    (
        "branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation",
        "_SequentialBoundMemoryPreparation.finalize_initial_owner",
        "memory_initial_finalization",
    ),
    (
        "branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner",
        "SequentialBoundMemoryRunCustody._build_runtime_owners",
        "memory_runtime_preparation",
    ),
    (
        "branespace.app.services.agents.runs.function_tools.execution.native_roles",
        "FunctionToolNativeRoles.compose_memory",
        "memory_callback_preparation",
    ),
    (
        "branespace.app.services.governance.connections.execution.tools",
        "RemoteFunctionToolExecutor.invoke",
        "remote_tool_execution",
    ),
    ("branespace.kernel.services.agent_runs.facts", "validate_agent_run_facts", "run_validation"),
    (
        "branespace.app.services.agents.sessions.context.history",
        "_materialize_bounded_conversation_history",
        "history",
    ),
    (
        "branespace.app.services.models.context.composition",
        "prepare_conversation_request",
        "context_build",
    ),
    (
        "branespace.app.services.models.context.journal",
        "ContextJournal.begin",
        "context_journal_begin",
    ),
    (
        "branespace.app.services.models.context.journal",
        "ContextJournal.publish",
        "context_publication",
    ),
    (
        "branespace.app.services.models.context.sources",
        "_validate_message_source_graphs",
        "context_source_graphs",
    ),
    (
        "branespace.app.services.models.context.preparation",
        "NativeRequestBudget.__init__",
        "provider_discovery",
    ),
    (
        "branespace.app.services.models.context.preparation",
        "NativeRequestBudget.prepare",
        "provider_measurement",
    ),
    (
        "branespace.app.services.agents.runs.core.terminalization",
        "write_success_terminal",
        "run_completion",
    ),
)


_STRUCTURAL_TABLE = re.compile(
    r"\b(?:all_tables|all_triggers|all_tab_privs|all_col_privs|"
    r"session_privs|role_tab_privs|role_sys_privs|user_role_privs|dba_role_privs)\b",
    re.I,
)
_SESSION_CUSTODY = re.compile(r"\bsession_roles\b|\bSYS_CONTEXT\s*\(\s*'USERENV'", re.I)
_SCHEMA_CURRENTNESS = re.compile(r"\bcore_schema_current\b", re.I)


def _statement_checks(statement):
    # A bundled admission/custody block still counts when it reads structural
    # metadata. Current enabled-role identity (session_roles) alone is not an
    # inventory of role definitions or privileges. Canonical admission's fresh
    # schema revision is currentness; physical audits are explicitly watched.
    # Never retain the SQL text.
    return tuple(
        label
        for label, pattern in (
            ("native_structure", _STRUCTURAL_TABLE),
            ("native_session_custody", _SESSION_CUSTODY),
            ("native_schema_currentness", _SCHEMA_CURRENTNESS),
        )
        if pattern.search(statement)
    )


def _oracle_checks(timer):
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase
    from branespace.data_layer.oracle.database.change_tracking import change_tracking_eligible
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner
    from branespace.data_layer.oracle.transactions.fixed_reads import _snapshot
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

    timer.watch(OracleUnitOfWork._native_witness, kind="storage_check", label="native_witness")
    timer.watch(change_tracking_eligible, kind="storage_check", label="native_structure")
    timer.watch(
        OracleConnectionOwner._audit_transport, kind="storage_check", label="native_structure"
    )
    for function, label in (
        (OracleUnitOfWork.transaction, "native_write_visit"),
        (OracleUnitOfWork.read_snapshot, "native_read_visit"),
        (_snapshot, "native_fixed_read_visit"),
    ):
        timer.watch(unwrap(function), kind="storage_visit", label=label)
    timer.storage_check_reasons(
        (
            (unwrap(OracleUnitOfWork.transaction), "entry"),
            (unwrap(OracleUnitOfWork.read_snapshot), "entry"),
            (unwrap(_snapshot), "entry"),
            (OracleUnitOfWork._verify_writer_exit, "end"),
            (StorageObservationPhase.finish, "end"),
            (StorageObservationPhase.accept_owned_writes, "write"),
            (OracleUnitOfWork.phase_checkpoint, "callback"),
            (OracleUnitOfWork.require_phase_unchanged, "callback"),
            (StorageObservationPhase.checkpoint, "callback"),
            (StorageObservationPhase.require_unchanged, "callback"),
        )
    )


def create_timer(*, model_port, observe_statement=None, mcp_http=None, mode="full"):
    if mode not in {"full", "minimal"}:
        raise ValueError("Unknown diagnostic timer mode.")
    timer = StageTimer(
        observe_statement=observe_statement,
        statement_check_classifier=_statement_checks if mode == "full" else None,
        statement_check_labels=(
            "native_structure",
            "native_session_custody",
            "native_schema_currentness",
        )
        if mode == "full"
        else (),
    )
    for module, attribute, label in _STAGES:
        value = import_module(module)
        for part in attribute.split("."):
            value = getattr(value, part)
        timer.watch(value, kind="stage", label=label)
    for module, attribute, label in (
        (
            "branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery",
            "FunctionToolOperationPresenter._publish_locked",
            "approval_requested",
        ),
        (
            "branespace.app.services.agents.tools.authority.operation_approval",
            "FunctionToolOperationApprovals.decide",
            "approval_received",
        ),
    ):
        value = import_module(module)
        for part in attribute.split("."):
            value = getattr(value, part)
        timer.watch(value, kind="marker", label=label)
    timer.watch(http.client.HTTPConnection._send_output, kind="send", label="model_request")
    timer.model_ports((model_port,))
    if mode == "minimal":
        return timer
    from branespace.app.services.governance.local_access.web_shell_presenter.waiting import (
        ReviewWake,
    )

    timer.watch(Condition.wait, kind="wait", label="approval_wait")
    timer.watch(ReviewWake.wait, kind="wait", label="approval_change_wait")
    for module, attribute, label in (
        (
            "branespace.app.services.extensions.runtime.mounted.publication_metadata",
            "_PublicationManifests.host_inputs",
            "publication_witness",
        ),
        (
            "branespace.app.services.models.embedding.binding_evidence",
            "_PreparedModelEmbeddingDefinition.resolve",
            "embedding_witness",
        ),
        (
            "branespace.app.runtime.plugins.declared_contract_catalog",
            "declared_contract_catalog",
            "contract_catalog",
        ),
        (
            "branespace.app.services.agents.sessions.context.history",
            "materialize_turn_history",
            "whole_history_build",
        ),
        ("branespace.kernel.domain.substrate.events", "Event.__post_init__", "event_validation"),
        (
            "branespace.data_layer.common.transactions.canonical_commands.event_commands",
            "_decode_stored_event",
            "stored_event_validation",
        ),
        (
            "branespace.data_layer.common.transactions.phase",
            "read_observed_record",
            "fact_acquisition",
        ),
        ("posixpath", "realpath", "path_resolution"),
    ):
        value = import_module(module)
        for part in attribute.split("."):
            value = getattr(value, part)
        timer.watch(value, kind="count", label=label)
    timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
    timer.watch(LeaseCursor.__next__, kind="cursor_next", label="native_row")
    timer.watch(ContentDecodeMemo.read, kind="decode", label="decoded_fact")
    codec = import_module("branespace.data_layer.sqlite.serialization.json_codec")
    timer.watch(codec.decode_json, kind="decode", label="validated_json")
    timer.watch(json.JSONDecoder.decode, kind="decode", label="json_decode")
    timer.watch(subprocess.Popen.__init__, kind="child", label="process_spawn")
    timer.watch(subprocess.Popen.communicate, kind="child", label="process_communicate")
    timer.watch(subprocess.Popen.wait, kind="child", label="process_wait")
    for function, label in (
        (http.client.HTTPConnection.connect, "http_connect"),
        (http.client.HTTPSConnection.connect, "https_connect"),
        (http.client.HTTPConnection.getresponse, "http_response"),
        (http.client.HTTPResponse.read, "http_read"),
        (http.client.HTTPResponse.read1, "http_read"),
    ):
        timer.watch(function, kind="network", label=label)
    if find_spec("oracledb") is not None:
        _oracle_checks(timer)
        driver = import_module("oracledb")
        for name in ("execute", "executemany", "fetchone", "fetchmany", "fetchall"):
            timer.watch_native_statement(getattr(driver.Cursor, name))
        native = import_module("branespace.data_layer.oracle.database.connection")
        for function, label in (
            (native.OracleConnectionOwner._prepare_owned, "native_admission"),
            (native._prepare_connection, "native_admission"),
            (native.OracleConnectionOwner.finish, "native_cleanup"),
            (native._release_preparation, "native_cleanup"),
        ):
            timer.watch(function, kind="stage", label=label)
    if mcp_http is not None:
        for function, label in (
            (mcp_http._open_connection, "mcp_connect"),
            (mcp_http._resolve, "mcp_resolve"),
            (mcp_http.Response._receive, "mcp_receive"),
            (ssl.SSLSocket.sendall, "mcp_tls_send"),
        ):
            timer.watch(function, kind="network", label=label)
    return timer
