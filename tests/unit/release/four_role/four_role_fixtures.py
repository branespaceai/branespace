"""Shared compatibility-lock and PTY fixtures for four-role release tests."""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import os
import pty
import select
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.computer_executions.trusted_presenter_rendering import (
    render_trusted_presenter_field,
)
from tools.compatibility import compatibility_lock
from tools.four_role_acceptance_support import cli as live_cli
from tools.four_role_acceptance_support.base import (
    COMPUTER_PROVIDER_ID,
    MEMORY_OBSERVE_PROVIDER_ID,
    MEMORY_RECALL_PROVIDER_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
    PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
    FourRoleAcceptanceError,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


def lock_fixture() -> dict[str, object]:
    plugin_ids = {
        "ollama": "ai.branespace.provider.ollama",
        "openai": "ai.branespace.provider.openai",
        "public_text_link_filter": PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID,
        "agentic_engine": "ai.branespace.core.agentic_engine",
        "memory": "ai.branespace.memory.local_vector",
        "macos_computer_resource": "ai.branespace.provider.computer.local_macos",
        "spatial_local_lexical": "ai.branespace.spatial.local_lexical",
    }
    plugins = {
        role: {
            "plugin_id": plugin_id,
            "plugin_version": "1.0.0",
            "source_manifest_sha256": digest(f"{role}-manifest".encode()),
            "activated_manifest_digest": digest(f"{role}-activated".encode()),
            "runtime_artifact_revision": digest(f"{role}-runtime".encode()),
        }
        for role, plugin_id in plugin_ids.items()
    }
    sidecar_specs = {
        "agent_run": (
            "agentic_engine",
            "agent.run",
            "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host",
        ),
        "leaf_model_infer": ("ollama", "model.infer", OLLAMA_INFERENCE_PROVIDER_ID),
        "model_embed": (
            "ollama",
            "model.embed",
            "ai.branespace.provider.ollama.embedding",
        ),
        "sequential_response_transform": (
            "public_text_link_filter",
            "agent.run.sequential.response.transform",
            PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
        ),
        "memory_recall": ("memory", "memory.recall", MEMORY_RECALL_PROVIDER_ID),
        "memory_observe": ("memory", "memory.observe", MEMORY_OBSERVE_PROVIDER_ID),
        "memory_revectorize": (
            "memory",
            "memory.revectorize",
            "ai.branespace.memory.local_vector.revectorize",
        ),
        "computer_execute": (
            "macos_computer_resource",
            "computer.execute",
            COMPUTER_PROVIDER_ID,
        ),
        "spatial_semantic_neighborhood_rank": (
            "spatial_local_lexical",
            "spatial.semantic_neighborhood.rank",
            "ai.branespace.spatial.local_lexical.default",
        ),
    }
    sidecars: dict[str, object] = {}
    for role, (plugin_role, capability, provider_id) in sidecar_specs.items():
        plugin = plugins[plugin_role]
        contract_digest = digest(f"{capability}-contract".encode())
        fallback = f"steward.{capability}", f"{capability}.v1", contract_digest
        contract = compatibility_lock.EXPECTED_FIXED_SIDECAR_CONTRACTS.get(role, fallback)
        sidecars[role] = {
            "provider_id": provider_id,
            "provider_plugin_id": plugin["plugin_id"],
            "capability_name": capability,
            "activated_manifest_digest": plugin["activated_manifest_digest"],
            "runtime_artifact_revision": plugin["runtime_artifact_revision"],
            "steward_plugin_id": contract[0],
            "contract_id": contract[1],
            "contract_digest": contract[2],
        }
    return {
        "schema_id": "branespace.release_compatibility_lock.v1",
        "schema_version": 1,
        "release": {
            "product": "branespace",
            "version": "0.1.0rc1",
            "channel": "internal_private_engineering_rc",
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "support_envelope": "macos_arm64_single_node_loopback.v1",
        },
        "source_pins": {
            "core": {"repository_id": "branespace", "commit": commit("core")},
            "ollama_provider": {
                "repository_id": "provider.ollama",
                "commit": commit("ollama-provider"),
            },
            "openai_provider": {
                "repository_id": "provider.openai",
                "commit": commit("openai-provider"),
            },
            "public_text_link_filter": {
                "repository_id": "provider.public_text_link_filter",
                "commit": commit("public-text-link-filter"),
            },
            "agentic_engine": {
                "repository_id": "agentic_engine",
                "commit": commit("agentic-engine"),
            },
            "memory": {"repository_id": "memory", "commit": commit("memory")},
            "macos_computer_resource": {
                "repository_id": "agentic_computer_resource_local",
                "commit": commit("computer"),
            },
            "spatial_local_lexical": {
                "repository_id": "spatial.local_lexical",
                "commit": commit("spatial-local-lexical"),
            },
        },
        "catalogs": {
            "digest_protocol": "branespace.release_catalog_tree.v1",
            "core": {"bundle_path": "catalogs/core", "tree_sha256": digest(b"core")},
            "ollama_provider": {
                "bundle_path": "catalogs/ollama-provider",
                "tree_sha256": digest(b"ollama-provider"),
            },
            "openai_provider": {
                "bundle_path": "catalogs/openai-provider",
                "tree_sha256": digest(b"openai-provider"),
            },
            "public_text_link_filter": {
                "bundle_path": "catalogs/public-text-link-filter",
                "tree_sha256": digest(b"public-text-link-filter"),
            },
            "agentic_engine": {
                "bundle_path": "catalogs/agentic-engine",
                "tree_sha256": digest(b"agentic-engine"),
            },
            "memory": {"bundle_path": "catalogs/memory", "tree_sha256": digest(b"memory")},
            "macos_computer_resource": {
                "bundle_path": "catalogs/macos-computer",
                "tree_sha256": digest(b"computer"),
            },
            "spatial_local_lexical": {
                "bundle_path": "catalogs/spatial-local-lexical",
                "tree_sha256": digest(b"spatial-local-lexical"),
            },
        },
        "plugins": plugins,
        "provider_sidecars": sidecars,
        "memory_candidate_probe": {
            "memory_plugin_id": plugin_ids["memory"],
            "memory_recall_provider_id": MEMORY_RECALL_PROVIDER_ID,
            "memory_observe_provider_id": MEMORY_OBSERVE_PROVIDER_ID,
            "memory_scope_id": "memory.scope.default",
        },
        "dependency_locks": {
            "server_macos_arm64_py314": {
                "bundle_path": "locks/pylock.server-macos-arm64-py314.toml",
                "sha256": digest(b"server"),
            },
            "dev_macos_arm64_py314": {
                "bundle_path": "locks/pylock.dev-macos-arm64-py314.toml",
                "sha256": digest(b"dev"),
            },
        },
        "operator_documents": {
            name: {
                "bundle_path": f"docs/{name}.md",
                "sha256": digest(name.encode()),
            }
            for name in (
                "changelog",
                "security_policy",
                "support_policy",
                "release_readme",
                "backup_restore_rollback",
                "compatibility_lock_and_bundle",
                "installation_and_verification",
                "operator_recovery",
                "web_shell_integration",
                "compatibility_lock_schema",
                "subgoal4_release_plan",
                "web_shell_presenter_proof_vector",
                "acceptance_audit_schema",
                "release_tag_receipt_schema",
                "acceptance_procedure_registry",
            )
        },
        "qualified_host": {
            "operating_system": "macos",
            "operating_system_version": "26.5.2",
            "operating_system_build": "25F84",
            "architecture": "arm64",
            "python_implementation": "CPython",
            "python_version": "3.14.5",
            "pip_version": "26.1.1",
        },
        "ollama": {
            "base_url": "http://127.0.0.1:11434",
            "client_executable_path": "/Applications/Ollama.app/Contents/Resources/ollama",
            "client_executable_sha256": digest(b"ollama-client"),
            "client_version": "0.32.6",
            "server_version": "0.32.6",
        },
        "models": {
            "inference": {
                "provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
                "capability_name": "model.infer",
                "model_id": "qwen3.6:27b",
                "manifest_sha256": (
                    "sha256:a50eda8ed977ab48a12431878896b27ffd5cef552c17af3317d9623b939a7f1e"
                ),
            },
            "embedding_source": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:4b",
                "manifest_sha256": (
                    "sha256:df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907"
                ),
                "dimensions": 2048,
            },
            "embedding_target": {
                "provider_id": "ai.branespace.provider.ollama.embedding",
                "capability_name": "model.embed",
                "model_id": "qwen3-embedding:0.6b",
                "manifest_sha256": (
                    "sha256:ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d"
                ),
                "dimensions": 1024,
            },
        },
        "artifacts": {
            "core_wheel": {
                "bundle_path": "artifacts/branespace-0.1.0rc1-py3-none-any.whl",
                "sha256": digest(b"wheel"),
            },
            "core_sdist": {
                "bundle_path": "artifacts/branespace-0.1.0rc1.tar.gz",
                "sha256": digest(b"sdist"),
            },
        },
    }


def digest(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def commit(label: str) -> str:
    return hashlib.sha1(label.encode(), usedforsecurity=False).hexdigest()


def _cli_resource_transcript(
    options: dict[str, object],
    *,
    execution_ready: bool,
    unavailable_code: str | None,
    multiplicity: int = 1,
) -> bytes:
    descriptor = options["computer_options"][0]["descriptor"]
    record = {
        "schema_id": "computer.resource.inspect_record.v1",
        "descriptor": descriptor,
        "execution_ready": execution_ready,
        "unavailable_code": unavailable_code,
    }
    projection = [record for _ in range(multiplicity)]
    return (
        b"\r\n".join(
            (
                b"Available computer resources:",
                compatibility_lock.canonical_json_bytes(projection),
                b"Type exactly: select <resource_reference>",
            )
        )
        + b"\r\n"
    )


def _runtime_projection(lock) -> dict[str, object]:
    agentic_plugin = next(item for item in lock.plugins if item.role == "agentic_engine")
    model_contract = next(
        item for item in lock.provider_sidecars if item.capability_name == "model.infer"
    )
    provider_sidecars = [item.public_mapping() for item in lock.provider_sidecars]
    provider_sidecars.append(
        {
            "provider_id": "ai.branespace.core.agentic_engine.default",
            "provider_plugin_id": agentic_plugin.plugin_id,
            "capability_name": "model.infer",
            "activated_manifest_digest": agentic_plugin.activated_manifest_digest,
            "runtime_artifact_revision": agentic_plugin.runtime_artifact_revision,
            "steward_plugin_id": model_contract.steward_plugin_id,
            "contract_id": model_contract.contract_id,
            "contract_digest": model_contract.contract_digest,
        }
    )
    return {
        "started": True,
        "source_error_count": 0,
        "source_conflict_count": 0,
        "lifecycle_error": None,
        "activation_error": None,
        "failed_import_count": 0,
        "failed_entrypoint_count": 0,
        "failed_provider_validation_count": 0,
        "provider_contract_sidecar_omitted_count": 0,
        "activated_plugin_omitted_count": 0,
        "activated_plugin_count": len(lock.plugins),
        "provider_contract_sidecar_count": len(provider_sidecars),
        "activated_plugins": [
            {
                "plugin_id": item.plugin_id,
                "manifest_digest": item.activated_manifest_digest,
                "runtime_artifact_revision": item.runtime_artifact_revision,
            }
            for item in lock.plugins
        ],
        "provider_contract_sidecars": provider_sidecars,
    }


def _invalid_runtime_sidecar_projections(lock) -> tuple[dict[str, object], ...]:
    variants = [_runtime_projection(lock) for _ in range(7)]
    sidecars = [item["provider_contract_sidecars"] for item in variants]
    sidecars[0].pop(0)
    variants[0]["provider_contract_sidecar_count"] -= 1
    sidecars[1][0]["contract_digest"] = digest(b"drift")
    sidecars[2][-1]["provider_plugin_id"] = "plugin.foreign"
    sidecars[3][-1]["runtime_artifact_revision"] = digest(b"drift")
    duplicate = dict(sidecars[4][-1])
    duplicate["capability_name"] = "model.embed"
    sidecars[4].append(duplicate)
    variants[4]["provider_contract_sidecar_count"] += 1
    variants[5]["provider_contract_sidecar_count"] -= 1
    sidecars[6][-1]["unexpected"] = "value"
    return tuple(variants)


def _assert_mocked_pty_cleanup_contract(test: unittest.TestCase) -> None:
    test.assertEqual(live_cli._PTY_PRESENTER_HANDOFF_SECONDS, 0.2)
    pid = 31_415
    terminal = argparse.Namespace(
        si_pid=pid,
        si_code=getattr(os, "CLD_EXITED", 1),
        si_status=0,
    )
    wrong_terminal = argparse.Namespace(
        si_pid=pid + 1,
        si_code=getattr(os, "CLD_EXITED", 1),
        si_status=0,
    )

    def group_signal(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == 0:
            raise ProcessLookupError

    group_signals: list[int] = []
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(live_cli.os, "waitid", return_value=terminal) as waitid,
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    test.assertEqual(waitid.call_count, 1)
    waitpid.assert_called_once_with(pid, 0)

    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ) as waitid,
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(waitid.call_count, 3)
    waitpid.assert_called_once_with(pid, 0)

    for hard_error in (ProcessLookupError(), PermissionError()):
        group_signals.clear()

        def racing_group_signal(
            process_group_id: int,
            signal_number: int,
            error: BaseException = hard_error,
        ) -> None:
            test.assertEqual(process_group_id, pid)
            group_signals.append(signal_number)
            if signal_number == signal.SIGKILL:
                raise error
            if signal_number == 0:
                raise ProcessLookupError

        with (
            test.subTest(hard_error=type(hard_error).__name__),
            patch.object(live_cli.os, "killpg", side_effect=racing_group_signal),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=(None, None, terminal),
            ) as waitid,
            patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
            patch.object(live_cli.select, "select", return_value=((), (), ())),
            patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
            patch.object(live_cli.sys, "platform", "darwin"),
        ):
            live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
        test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
        test.assertEqual(waitid.call_count, 3)
        waitpid.assert_called_once_with(pid, 0)

    group_signals.clear()
    exact_signals: list[int] = []

    def failed_group_interrupt(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == signal.SIGINT:
            raise PermissionError
        if signal_number == 0:
            raise ProcessLookupError

    def exact_signal(process_id: int, signal_number: int) -> None:
        test.assertEqual(process_id, pid)
        exact_signals.append(signal_number)

    with (
        patch.object(live_cli.os, "killpg", side_effect=failed_group_interrupt),
        patch.object(live_cli.os, "kill", side_effect=exact_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((), (), ())),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(exact_signals, [signal.SIGINT])
    group_signals.clear()
    exact_signals.clear()

    def failed_exact_signal(process_id: int, signal_number: int) -> None:
        exact_signal(process_id, signal_number)
        raise PermissionError

    with (
        patch.object(live_cli.os, "killpg", side_effect=failed_group_interrupt),
        patch.object(live_cli.os, "kill", side_effect=failed_exact_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    test.assertEqual(exact_signals, [signal.SIGINT])
    group_signals.clear()

    def non_darwin_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == signal.SIGKILL:
            raise PermissionError

    with (
        patch.object(live_cli.os, "killpg", side_effect=non_darwin_permission),
        patch.object(live_cli.os, "waitid", side_effect=(terminal, terminal)),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "linux"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL])
    group_signals.clear()

    def darwin_post_fence_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        if signal_number == 0:
            raise PermissionError

    with (
        patch.object(
            live_cli.os,
            "killpg",
            side_effect=darwin_post_fence_permission,
        ),
        patch.object(live_cli.os, "waitid", return_value=terminal),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "darwin"),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    group_signals.clear()

    def darwin_strict_absence_permission(
        process_group_id: int,
        signal_number: int,
    ) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)
        raise PermissionError

    with (
        patch.object(
            live_cli.os,
            "killpg",
            side_effect=darwin_strict_absence_permission,
        ),
        patch.object(live_cli.os, "waitid", side_effect=(terminal, terminal)),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.sys, "platform", "darwin"),
        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", -1.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    for hard_error in (ProcessLookupError(), PermissionError()):
        group_signals.clear()
        exact_signals.clear()

        def nonterminal_hard_failure(
            process_group_id: int,
            signal_number: int,
            error: BaseException = hard_error,
        ) -> None:
            test.assertEqual(process_group_id, pid)
            group_signals.append(signal_number)
            if signal_number == signal.SIGKILL:
                raise error

        with (
            test.subTest(nonterminal_hard_error=type(hard_error).__name__),
            patch.object(
                live_cli.os,
                "killpg",
                side_effect=nonterminal_hard_failure,
            ),
            patch.object(live_cli.os, "kill", side_effect=exact_signal),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=(None, None, None, terminal),
            ),
            patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
            patch.object(live_cli.select, "select", return_value=((), (), ())),
            patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
            patch.object(live_cli.sys, "platform", "linux"),
            test.assertRaises(FourRoleAcceptanceError) as caught,
        ):
            live_cli._settle_failed_pty_process(pid=pid, master=99)
        test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
        test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL])
        test.assertEqual(exact_signals, [signal.SIGKILL])
    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(live_cli.os, "waitid", side_effect=AttributeError),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)) as waitpid,
        patch.object(live_cli.select, "select", return_value=((), (), ())),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    waitpid.assert_called_once_with(pid, os.WNOHANG)
    for ownership_loss in (ChildProcessError(), wrong_terminal):
        with (
            test.subTest(ownership_loss=type(ownership_loss).__name__),
            patch.object(
                live_cli.os,
                "waitid",
                side_effect=ownership_loss if isinstance(ownership_loss, BaseException) else None,
                return_value=None if isinstance(ownership_loss, BaseException) else ownership_loss,
            ),
            patch.object(live_cli.os, "killpg") as killpg,
            patch.object(live_cli.os, "kill") as kill,
            patch.object(live_cli.os, "waitpid") as waitpid,
            test.assertRaises(FourRoleAcceptanceError) as caught,
        ):
            live_cli._settle_failed_pty_process(pid=pid, master=99)
        test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
        killpg.assert_not_called()
        kill.assert_not_called()
        waitpid.assert_not_called()
    group_signals.clear()
    with (
        patch.object(live_cli.os, "killpg", side_effect=group_signal),
        patch.object(
            live_cli.os,
            "waitid",
            side_effect=(None, None, terminal),
        ),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(
            live_cli.os,
            "read",
            return_value=b"x" * (live_cli.MAX_CAPTURE_BYTES + 1),
        ),
        patch.object(live_cli, "_PTY_INTERRUPT_GRACE_SECONDS", 0.0),
    ):
        live_cli._settle_failed_pty_process_exact(pid=pid, master=99)
    test.assertEqual(group_signals, [signal.SIGINT, signal.SIGKILL, 0])
    group_signals.clear()

    def group_never_drains(process_group_id: int, signal_number: int) -> None:
        test.assertEqual(process_group_id, pid)
        group_signals.append(signal_number)

    with (
        patch.object(live_cli.os, "killpg", side_effect=group_never_drains),
        patch.object(live_cli.os, "waitid", return_value=terminal),
        patch.object(live_cli.os, "waitpid", return_value=(pid, 0)),
        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", -1.0),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertEqual(group_signals, [signal.SIGKILL, 0])
    private_error = PermissionError("private process detail")
    with (
        patch.object(
            live_cli,
            "_settle_failed_pty_process_exact",
            side_effect=private_error,
        ),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli._settle_failed_pty_process(pid=pid, master=99)
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    test.assertNotIn("private process detail", str(caught.exception))
    test.assertIsNone(caught.exception.__cause__)
    test.assertTrue(caught.exception.__suppress_context__)
    sentinel = FourRoleAcceptanceError("sentinel PTY failure")
    ordering: list[str] = []

    def settle_before_close(*, pid: int, master: int) -> None:
        test.assertEqual((pid, master), (31_415, 99))
        ordering.append("settle")

    def close_after_settlement(master: int) -> None:
        test.assertEqual(master, 99)
        ordering.append("close")

    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli, "pty_write", side_effect=sentinel),
        patch.object(
            live_cli,
            "_settle_failed_pty_process",
            side_effect=settle_before_close,
        ),
        patch.object(live_cli.os, "close", side_effect=close_after_settlement),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal="fixture goal",
            hidden_packet=None,
            expected_schema_id="fixture.v1",
        )
    test.assertIs(caught.exception, sentinel)
    test.assertEqual(ordering, ["settle", "close"])

    handoff_events: list[tuple[str, object]] = []

    def record_handoff_sleep(seconds: float) -> None:
        handoff_events.append(("sleep", seconds))

    def record_handoff_write(descriptor: int, data: bytes) -> None:
        test.assertEqual(descriptor, 99)
        handoff_events.append(("write", data))

    with (
        patch.object(live_cli.time, "sleep", side_effect=record_handoff_sleep),
        patch.object(live_cli, "pty_write", side_effect=record_handoff_write),
    ):
        live_cli._write_after_presenter_handoff(99, b"select resource-reference\n")
        live_cli._write_after_presenter_handoff(99, b"run 0123456789abcdef\n")
    test.assertEqual(
        handoff_events,
        [
            ("sleep", live_cli._PTY_PRESENTER_HANDOFF_SECONDS),
            ("write", b"select resource-reference\n"),
            ("sleep", live_cli._PTY_PRESENTER_HANDOFF_SECONDS),
            ("write", b"run 0123456789abcdef\n"),
        ],
    )

    approval_line = (
        render_trusted_presenter_field(
            "approval_phrase",
            "run 0123456789abcdef",
        )
        + b"\n"
    )
    outputs = iter((live_cli._SEQUENTIAL_PACKET_INPUT_READY + b"\r\n", approval_line, b""))
    live_then_terminal = (
        live_cli._PtyLeaderState(False, False, False, False),
        live_cli._PtyLeaderState(False, False, False, False),
        live_cli._PtyLeaderState(True, False, False, False, 0),
    )

    def append_approval(_master: int, transcript: bytearray) -> None:
        transcript.extend(next(outputs))

    validation_error = FourRoleAcceptanceError("sentinel validation failure")
    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli, "_require_hidden_pty_input") as hidden_ready,
        patch.object(live_cli, "pty_write") as packet_write,
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(live_cli, "_drain_pty_once", side_effect=append_approval),
        patch.object(live_cli, "_drain_pty_to_eof"),
        patch.object(live_cli, "_write_after_presenter_handoff") as handoff,
        patch.object(live_cli, "_observe_pty_leader", side_effect=live_then_terminal),
        patch.object(
            live_cli,
            "extract_schema_payload",
            side_effect=validation_error,
        ),
        patch.object(live_cli, "_reap_pty_leader_exact") as reap,
        patch.object(live_cli, "_settle_failed_pty_process") as settle,
        patch.object(live_cli.os, "close"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal=None,
            hidden_packet={"fixture": True},
            expected_schema_id="fixture.v1",
        )
    test.assertIs(caught.exception, validation_error)
    hidden_ready.assert_called_once_with(99)
    packet_write.assert_called_once_with(99, b'{"fixture":true}\n')
    handoff.assert_called_once_with(99, b"run 0123456789abcdef\n")
    settle.assert_called_once_with(pid=pid, master=99)
    reap.assert_not_called()

    outputs = iter((live_cli._SEQUENTIAL_PACKET_INPUT_READY + b"\r\n", approval_line, b""))
    with (
        patch.object(live_cli.pty, "fork", return_value=(pid, 99)),
        patch.object(live_cli.os, "set_blocking"),
        patch.object(live_cli, "_require_hidden_pty_input"),
        patch.object(live_cli, "pty_write"),
        patch.object(live_cli.select, "select", return_value=((99,), (), ())),
        patch.object(live_cli, "_drain_pty_once", side_effect=append_approval),
        patch.object(live_cli, "_drain_pty_to_eof"),
        patch.object(live_cli, "_observe_pty_leader", side_effect=live_then_terminal),
        patch.object(live_cli, "extract_schema_payload", return_value={}),
        patch.object(live_cli, "_reap_pty_leader_exact", return_value=1 << 8),
        patch.object(live_cli, "_settle_failed_pty_process") as settle,
        patch.object(live_cli.os, "close"),
        test.assertRaises(FourRoleAcceptanceError) as caught,
    ):
        live_cli.run_pty_dialog(
            command=(sys.executable, "-c", "raise SystemExit"),
            cwd=PROJECT_ROOT,
            goal=None,
            hidden_packet={"fixture": True},
            expected_schema_id="fixture.v1",
        )
    test.assertEqual(str(caught.exception), live_cli._PTY_CUSTODY_ERROR)
    settle.assert_not_called()


def _assert_native_pty_cleanup_contract(test: unittest.TestCase) -> None:
    _assert_native_pty_presenter_handoff(test)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for cooperative in (True, False):
            with test.subTest(cooperative=cooperative):
                marker = root / ("graceful" if cooperative else "forced")
                source = _pty_cleanup_fixture_source(
                    marker=marker,
                    cooperative=cooperative,
                )
                pid, master = pty.fork()
                if pid == 0:  # pragma: no cover - native child fixture
                    try:
                        os.execv(
                            sys.executable,
                            (sys.executable, "-I", "-S", "-B", "-c", source),
                        )
                    except BaseException:
                        os._exit(127)
                settled = False
                child_pid: int | None = None
                try:
                    os.set_blocking(master, False)
                    child_pid = _wait_for_pty_fixture_ready(master)
                    with (
                        patch.object(
                            live_cli,
                            "_PTY_INTERRUPT_GRACE_SECONDS",
                            2.0 if cooperative else 0.05,
                        ),
                        patch.object(live_cli, "_PTY_HARD_REAP_SECONDS", 2.0),
                    ):
                        live_cli._settle_failed_pty_process_exact(
                            pid=pid,
                            master=master,
                        )
                    with test.assertRaises(ChildProcessError):
                        os.waitpid(pid, os.WNOHANG)
                    with test.assertRaises(ProcessLookupError):
                        os.killpg(pid, 0)
                    _wait_for_process_absence(child_pid)
                    settled = True
                finally:
                    with contextlib.suppress(OSError):
                        os.close(master)
                    if not settled:
                        state = live_cli._observe_pty_leader(pid, allow_reap=False)
                        if not (state.ownership_lost or state.reaped or state.degraded):
                            group_signaled = False
                            try:
                                os.killpg(pid, signal.SIGKILL)
                            except OSError:
                                pass
                            else:
                                group_signaled = True
                            if group_signaled or state.terminal:
                                with contextlib.suppress(ChildProcessError):
                                    os.waitpid(pid, 0)
                    if child_pid is not None:
                        _wait_for_process_absence(child_pid)
                test.assertEqual(marker.exists(), cooperative)
                if cooperative:
                    test.assertEqual(marker.read_text(encoding="ascii"), str(child_pid))


def _assert_native_pty_presenter_handoff(test: unittest.TestCase) -> None:
    resource_reference = "12345678-1234-4234-9234-123456789abc"
    approval_phrase = "run 0123456789abcdef"
    source = f"""
import array
import fcntl
import sys
import termios
import time

def answer_after_purge(display):
    sys.stdout.buffer.write(display)
    sys.stdout.buffer.flush()
    descriptor = sys.stdin.fileno()
    deadline = time.monotonic() + 0.1
    while time.monotonic() < deadline:
        queued = array.array("i", [0])
        fcntl.ioctl(descriptor, termios.FIONREAD, queued, True)
        if queued[0] != 0:
            break
        time.sleep(0.001)
    termios.tcflush(descriptor, termios.TCIFLUSH)
    return sys.stdin.buffer.readline()

if sys.stdin.buffer.read() != b"fixture goal\\n":
    raise SystemExit(2)
selection = answer_after_purge(
    b"Available computer resources:\\n[]\\n"
    b"Type exactly: select <resource_reference>\\n"
)
if selection != b"select {resource_reference}\\n":
    raise SystemExit(3)
approval = answer_after_purge(b'approval_phrase = "{approval_phrase}"\\n')
if approval != b"{approval_phrase}\\n":
    raise SystemExit(4)
sys.stdout.write('{{"schema_id":"fixture.presenter_handoff.v1","state":"passed"}}\\n')
sys.stdout.flush()
"""
    with (
        patch.object(
            live_cli,
            "safe_resource_reference_from_cli_transcript",
            return_value=resource_reference,
        ),
        patch.object(live_cli, "PTY_TIMEOUT_SECONDS", 3.0),
    ):
        payload = live_cli.run_pty_dialog(
            command=(sys.executable, "-I", "-S", "-B", "-c", source),
            cwd=PROJECT_ROOT,
            goal="fixture goal",
            hidden_packet=None,
            expected_schema_id="fixture.presenter_handoff.v1",
        )
    test.assertEqual(
        payload,
        {"schema_id": "fixture.presenter_handoff.v1", "state": "passed"},
    )


def _pty_cleanup_fixture_source(*, marker: Path, cooperative: bool) -> str:
    detached_child_setup = "    os.setsid()\n" if cooperative else ""
    behavior = (
        """
def stop(_signal_number, _frame):
    os.kill(child, signal.SIGTERM)
    os.waitpid(child, 0)
    with open(marker, "w", encoding="ascii") as stream:
        stream.write(str(child))
    raise SystemExit(0)
signal.signal(signal.SIGINT, stop)
"""
        if cooperative
        else "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    )
    return f"""
import os
import signal
import time
marker = {str(marker)!r}
ready_read, ready_write = os.pipe()
child = os.fork()
if child == 0:
    os.close(ready_read)
{detached_child_setup}    signal.signal(signal.SIGINT, signal.SIG_IGN)
    original_parent = os.getppid()
    parent_loss_deadline = time.monotonic() + 10.0
    os.write(ready_write, b"1")
    os.close(ready_write)
    while os.getppid() == original_parent and time.monotonic() < parent_loss_deadline:
        time.sleep(0.05)
    raise SystemExit(0)
os.close(ready_write)
if os.read(ready_read, 1) != b"1":
    raise SystemExit(2)
os.close(ready_read)
{behavior}
print(f"READY {{child}}", flush=True)
while True:
    signal.pause()
"""


def _wait_for_pty_fixture_ready(master: int) -> int:
    deadline = time.monotonic() + 5.0
    output = bytearray()
    while time.monotonic() < deadline:
        readable, _, _ = select.select((master,), (), (), 0.05)
        if not readable:
            continue
        try:
            output.extend(os.read(master, 65_536))
        except OSError as exc:
            if exc.errno == errno.EIO:
                break
            raise
        for line in output.replace(b"\r", b"").split(b"\n"):
            if line.startswith(b"READY "):
                return int(line.removeprefix(b"READY "))
    raise AssertionError("PTY cleanup fixture did not become ready")


def _wait_for_process_absence(process_id: int) -> None:
    deadline = time.monotonic() + 2.0
    while True:
        try:
            os.kill(process_id, 0)
        except ProcessLookupError:
            return
        if time.monotonic() >= deadline:
            raise AssertionError("PTY cleanup fixture child did not settle")
        time.sleep(0.01)


__all__ = (
    "_assert_mocked_pty_cleanup_contract",
    "_assert_native_pty_cleanup_contract",
    "_cli_resource_transcript",
    "_runtime_projection",
    "digest",
    "lock_fixture",
)
