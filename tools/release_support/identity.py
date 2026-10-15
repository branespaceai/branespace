"""Immutable identity and contract constants for Branespace Core releases."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from tools.release_foundation.errors import ReleaseValidationError as ReleaseValidationError
from tools.repository.repository_paths import REPOSITORY_ROOT


def load_source_version_literal() -> str:
    version_path = REPOSITORY_ROOT / "branespace/release_identity/__init__.py"
    try:
        contents = version_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(f"cannot read {version_path}: {exc}") from exc
    matches = re.findall(r'^__version__ = "([^"]+)"$', contents, re.MULTILINE)
    if len(matches) != 1:
        raise RuntimeError(f"{version_path} must define one literal __version__")
    return matches[0]


CORE_VERSION: Final = load_source_version_literal()
QUALIFIED_PYTHON: Final = (3, 14, 5)
QUALIFIED_PLATFORM: Final = "darwin"
QUALIFIED_MACHINE: Final = "arm64"
QUALIFIED_MACOS_VERSION: Final = "26.5.2"
QUALIFIED_MACOS_BUILD: Final = "25F84"
# 2026-08-06T00:00:00Z, the fixed 0.1.0rc1 source archive timestamp.
SOURCE_DATE_EPOCH: Final = 1_785_974_400
CONSOLE_ENTRY_POINTS: Final = {
    "branespace": "branespace.app.cli.main:main",
}
CORE_LEGAL_SOURCE_FILES: Final = (
    "LICENSE",
    "docs/legal/COPYRIGHT",
    "LICENSING.md",
    "docs/legal/NOTICE",
)
CORE_MIGRATION_ROOTS: Final = tuple(
    f"branespace/data_layer/{provider}/migrations"
    for provider in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver")
)
CORE_DATABASE_PROFILE_FILES: Final = frozenset(
    {
        *(
            f"branespace/data_layer/{provider}/database/fingerprint_profile.json"
            for provider in ("postgresql", "oracle", "mysql", "sqlserver")
        ),
        "branespace/data_layer/postgresql/database/archive_profile.json",
    }
)
CORE_SOURCE_ONLY_DOCUMENTS: Final = frozenset(
    {
        "branespace/data_layer/postgresql/database/README.md",
    }
)
WHEEL_DIST_INFO_FILES: Final = frozenset(
    {
        "METADATA",
        "WHEEL",
        "entry_points.txt",
        "top_level.txt",
        "RECORD",
        *(f"licenses/{path}" for path in CORE_LEGAL_SOURCE_FILES),
    }
)
SDIST_EGG_INFO_FILES: Final = frozenset(
    {
        "PKG-INFO",
        "SOURCES.txt",
        "dependency_links.txt",
        "entry_points.txt",
        "requires.txt",
        "top_level.txt",
    }
)
SDIST_ROOT_GENERATED_FILES: Final = frozenset({"PKG-INFO", "setup.cfg"})
EXPECTED_SDIST_SETUP_CFG: Final = b"[egg_info]\ntag_build = \ntag_date = 0\n\n"

SERVER_START_TIMEOUT_SECONDS: Final = 15.0
SERVER_STOP_TIMEOUT_SECONDS: Final = 15.0
MAX_LOOPBACK_RESPONSE_BYTES: Final = 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES: Final = 4 * 1024 * 1024
SERVER_CLEAN_SHUTDOWN_MARKERS: Final = (
    "Application shutdown complete.",
    "Finished server process",
)

SERVER_LOCK: Final = REPOSITORY_ROOT / "docs/release/locks/pylock.server-macos-arm64-py314.toml"
DEV_LOCK: Final = REPOSITORY_ROOT / "docs/release/locks/pylock.dev-macos-arm64-py314.toml"
SERVER_LOCK_SHA256: Final = "ed03974eb1f183800c82367cf45f3a48c7ef5a4eb4d45917d84448be6208a6c4"
DEV_LOCK_SHA256: Final = "143c76369203ec476f824eb9be92d9a1ffda243e3753cf19e75a9e7541c365a9"

SERVER_LOCKED_VERSIONS: Final = {
    "annotated-doc": "0.0.4",
    "annotated-types": "0.7.0",
    "anyio": "4.13.0",
    "cffi": "2.1.1",
    "click": "8.4.1",
    "cryptography": "46.0.7",
    "fastapi": "0.136.3",
    "h11": "0.16.0",
    "idna": "3.18",
    "pycparser": "3.0",
    "pydantic": "2.13.4",
    "pydantic-core": "2.46.4",
    "starlette": "1.2.1",
    "typing-extensions": "4.15.0",
    "typing-inspection": "0.4.2",
    "uvicorn": "0.49.0",
}
DEV_LOCKED_VERSIONS: Final = {
    **SERVER_LOCKED_VERSIONS,
    "build": "1.5.0",
    "certifi": "2026.5.20",
    "httpcore": "1.0.9",
    "httpcore2": "2.3.0",
    "httpx": "0.28.1",
    "httpx2": "2.3.0",
    "packaging": "26.3",
    "pyproject-hooks": "1.2.0",
    "ruff": "0.15.16",
    "setuptools": "83.0.0",
    "truststore": "0.10.4",
}
PLATFORM_WHEELS: Final = {
    "cffi": "macosx_11_0_arm64",
    "cryptography": "macosx_10_9_universal2",
    "pydantic-core": "macosx_11_0_arm64",
    "ruff": "macosx_11_0_arm64",
}
# Source/package metadata expectations. These declarations do not qualify a
# dependency closure: the frozen locks retain their independent gate.
SERVER_REQUIREMENTS: Final = (
    "PyYAML>=6.0.2,<7",
    "Pillow>=12.3,<13",
    "cryptography>=46,<47",
    "fastapi>=0.136.3,<0.137.0",
    "pydantic>=2.13.4,<2.14.0",
    "starlette>=1.2.1,<1.3.0",
    "tuf==7.0.1",
    "securesystemslib==1.5.1",
    "urllib3==2.8.0",
    "uvicorn>=0.49.0,<0.50.0",
)
DEV_REQUIREMENTS: Final = (
    "Authlib==1.8.0",
    "PyYAML>=6.0.2,<7",
    "Pillow>=12.3,<13",
    "build>=1.5.0,<1.6.0",
    "cryptography>=46,<47",
    "fastapi>=0.136.3,<0.137.0",
    "httpx>=0.28.1,<0.29.0",
    "httpx2>=2.3.0,<2.4.0",
    "joserfc==1.7.5",
    "pydantic>=2.13.4,<2.14.0",
    "ruff>=0.15.16,<0.16.0",
    "setuptools>=83.0.0,<84.0.0",
    "starlette>=1.2.1,<1.3.0",
    "tuf==7.0.1",
    "securesystemslib==1.5.1",
    "urllib3==2.8.0",
    "uvicorn>=0.49.0,<0.50.0",
)
CORE_OPTIONAL_REQUIREMENTS: Final = MappingProxyType(
    {
        "dev": DEV_REQUIREMENTS,
        "registry": (
            "cryptography>=46,<47",
            "tuf==7.0.1",
            "securesystemslib==1.5.1",
            "urllib3==2.8.0",
        ),
        "identity": ("Authlib==1.8.0", "httpx2>=2.3.0,<2.4.0", "joserfc==1.7.5"),
        "postgres": ("psycopg[binary]==3.3.6",),
        "oracle": ("oracledb==26.0.1",),
        "mysql": ("PyMySQL==1.2.3",),
        "sqlserver": ("pyodbc==5.3.0",),
        "server": SERVER_REQUIREMENTS,
    }
)


def _metadata_requirement(value: str) -> str:
    # Normalize only the literal declarations above, not arbitrary PEP 508 input.
    match = re.fullmatch(r"([A-Za-z0-9_.-]+(?:\[[a-z0-9_-]+\])?)([<=>].+)", value)
    if match is None:
        raise RuntimeError("unsupported literal Core requirement declaration")
    name, bounds = match.groups()
    return name + ",".join(sorted(bounds.split(",")))


EXPECTED_WHEEL_REQUIREMENTS: Final = frozenset(
    f'{_metadata_requirement(requirement)}; extra == "{extra}"'
    for extra, requirements in CORE_OPTIONAL_REQUIREMENTS.items()
    for requirement in requirements
)
EXPECTED_SDIST_REQUIRES: Final = "".join(
    f"\n[{extra}]\n" + "".join(_metadata_requirement(value) + "\n" for value in requirements)
    for extra, requirements in sorted(CORE_OPTIONAL_REQUIREMENTS.items())
).encode("utf-8")

EXPECTED_MIGRATIONS: Final = tuple(
    f"{number:04}_{name}.sql"
    for number, name in (
        (1, "baseline"),
        (2, "plugin_lifecycle"),
        (3, "permission_grants"),
        (4, "command_idempotency"),
        (5, "permission_grant_lifecycle"),
        (6, "connections"),
        (7, "scoped_permission_grants"),
        (8, "relation_adjacency"),
        (9, "memory_revectorization_job_authorizations"),
        (10, "command_idempotency_profile_namespace"),
        (11, "computer_execution"),
        (12, "agent_run_sequential_delegations"),
        (13, "agent_run_delegated_computer_execution"),
        (14, "agent_run_sequential_initial_challenges"),
        (15, "agent_run_sequential_response_construction_challenges"),
        (16, "agent_run_model_only_composition_presets"),
        (17, "model_embedding_target_presets"),
        (18, "plugin_registry_sources"),
        (19, "conversation_agent_turns"),
        (20, "durable_agent_session_workspace"),
        (21, "agent_run_sequential_composition_presets"),
        (22, "conversation_turn_contextual_attachments"),
        (23, "conversation_turn_execution_profile"),
    )
)
EXPECTED_BLANK_STATUS_CHECKS: Final = {
    "home directories": "present",
    "database": "reachable",
    "migrations": (
        f"{len(EXPECTED_MIGRATIONS)} applied, latest {EXPECTED_MIGRATIONS[-1].split('_', 1)[0]}"
    ),
    "event ledger": "table present",
    "brane registry": "present",
    "runtime tables": "present",
    "object store": "configured",
    "source plugin manifests": "0 discovered, 0 invalid, 0 conflicts",
    "installed plugins": "0 installed",
    "enabled plugins": "0 enabled",
    "permission grants": "0 active grants",
    "activation preflight": "0 eligible, 0 blocked",
    "activated plugins": "0 activated",
    "runtime-loaded plugins": (
        "0 loaded, 0 skipped not activated, 0 skipped no runtime entrypoint, "
        "0 failed import, 0 failed entrypoint, 0 failed provider validation"
    ),
    "declared capabilities": "0 declared (0 provides, 0 requires)",
    "declared plugin contracts": (
        "0 declared (0 brane types, 0 relation types, 0 event types, 0 projections, 0 streams)"
    ),
    "declared settings schemas": "0 declared",
    "active capability providers": "0 active providers",
}
SHA256_PATTERN: Final = re.compile(r"[0-9a-f]{64}")
VERSION_PATTERN: Final = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:a|b|rc)[0-9]+")
GIT_COMMIT_PATTERN: Final = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True)
class ReleaseArtifacts:
    directory: Path
    wheel: Path
    sdist: Path
    checksums: Path
