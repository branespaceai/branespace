"""Immutable identity and contract constants for Branespace Core releases."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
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
QUALIFIED_MACOS_VERSION: Final = "27.0.1"
QUALIFIED_MACOS_BUILD: Final = "26A434"


class BuildProfile(StrEnum):
    """Fixed Core build targets. The original host remains the only acceptance target."""

    ORIGINAL = "original"
    HOTFIX_5 = "hotfix.5"

    @property
    def macos(self) -> tuple[str, str]:
        if self is BuildProfile.HOTFIX_5:
            return ("27.2.1", "26B131")
        return (QUALIFIED_MACOS_VERSION, QUALIFIED_MACOS_BUILD)

    @property
    def envelope(self) -> str:
        if self is BuildProfile.HOTFIX_5:
            return "macos_arm64_single_node_loopback.hotfix5.v1"
        return "macos_arm64_single_node_loopback.v1"


# Midnight UTC on the 0.1.0 release freeze date.
SOURCE_DATE_EPOCH: Final = 1_795_996_800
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
CORE_ONBOARDING_POLICY_FILES: Final = frozenset(
    {
        "branespace/app/services/onboarding/provider_policy.json",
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

SERVER_LOCK: Final = (
    REPOSITORY_ROOT / "docs/release/locks/0.1.0/pylock.server-macos-arm64-py314.toml"
)
DEV_LOCK: Final = REPOSITORY_ROOT / "docs/release/locks/0.1.0/pylock.dev-macos-arm64-py314.toml"
SERVER_LOCK_SHA256: Final = "f707c876f1b42257c43374267c9dc048334b89424a0ac6700884db878dee3e69"
DEV_LOCK_SHA256: Final = "b722c18a577d2f0cfde691d16a1bad17bda00e8d987f57619e031e77c3b2bcb3"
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
    "pillow": "12.3.0",
    "pycparser": "3.0",
    "pydantic": "2.13.4",
    "pydantic-core": "2.46.4",
    "pyyaml": "6.0.4",
    "securesystemslib": "1.5.1",
    "starlette": "1.2.1",
    "tuf": "7.0.1",
    "typing-extensions": "4.15.0",
    "typing-inspection": "0.4.2",
    "urllib3": "2.8.0",
    "uvicorn": "0.49.0",
}
DEV_LOCKED_VERSIONS: Final = {
    **SERVER_LOCKED_VERSIONS,
    "authlib": "1.8.0",
    "build": "1.5.0",
    "certifi": "2026.5.20",
    "httpcore": "1.0.9",
    "httpcore2": "2.3.0",
    "httpx": "0.28.1",
    "httpx2": "2.3.0",
    "joserfc": "1.7.5",
    "numkong": "7.8.7",
    "numpy": "2.5.2",
    "oracledb": "26.0.1",
    "packaging": "26.3",
    "psycopg": "3.3.6",
    "psycopg-binary": "3.3.6",
    "pymysql": "1.2.3",
    "pyodbc": "5.3.0",
    "pyproject-hooks": "1.2.0",
    "ruff": "0.15.16",
    "setuptools": "83.0.0",
    "tqdm": "4.70.1",
    "truststore": "0.10.4",
    "usearch": "2.26.2",
}
PLATFORM_WHEELS: Final = {
    "cffi": "macosx_11_0_arm64",
    "cryptography": "macosx_10_9_universal2",
    "numkong": "macosx_11_0_arm64",
    "numpy": "macosx_14_0_arm64",
    "oracledb": "macosx_10_15_universal2",
    "pillow": "macosx_11_0_arm64",
    "psycopg-binary": "macosx_11_0_arm64",
    "pydantic-core": "macosx_11_0_arm64",
    "pyodbc": "macosx_11_0_arm64",
    "pyyaml": "macosx_11_0_arm64",
    "ruff": "macosx_11_0_arm64",
    "usearch": "macosx_11_0_arm64",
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

EXPECTED_BLANK_STATUS_CHECKS: Final = {
    "home directories": "present",
    "database": "selected store reachable",
    "migrations": "selected schema current",
    "event ledger": "selected ledger readable",
    "brane registry": "selected graph readable",
    "runtime tables": "selected runtime readable",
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
VERSION_PATTERN: Final = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?")
GIT_COMMIT_PATTERN: Final = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True)
class ReleaseArtifacts:
    directory: Path
    wheel: Path
    sdist: Path
    checksums: Path
