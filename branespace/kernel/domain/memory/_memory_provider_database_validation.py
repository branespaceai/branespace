from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MIGRATION_CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255


def validate_memory_provider_database_identifier(
    field_name: str,
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise error_type(f"{field_name} must be a canonical string.")
    if (
        len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise error_type(f"{field_name} must be a lowercase dotted identifier.")
    return value


def validate_memory_provider_database_version(
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or _VERSION_PATTERN.fullmatch(value) is None:
        raise error_type("plugin_version must use numeric x.y.z format.")
    return value


def validate_memory_provider_database_sha256(
    field_name: str,
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise error_type(f"{field_name} must be a canonical SHA-256 digest.")
    return value


def validate_memory_provider_database_uuid(
    field_name: str,
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str:
        raise error_type(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise error_type(f"{field_name} must be a canonical UUID.") from exc
    if str(parsed) != value:
        raise error_type(f"{field_name} must be a canonical UUID.")
    return value


def normalize_memory_provider_database_migrations(
    value: Any,
    *,
    migration_type: type,
    error_type: type[ValueError],
) -> tuple[tuple[str, str], ...]:
    # Selected-database schemas belong to the storage adapter. A feature
    # release may declare no migrations; seal that exact absence as well.
    if type(value) is not tuple:
        raise error_type("migrations must be an exact tuple.")
    migrations: list[tuple[str, str]] = []
    seen_paths: set[str] = set()
    for migration in value:
        if type(migration) is not migration_type:
            raise error_type("migrations must contain MemoryProviderDatabaseMigration values.")
        try:
            migration_path = validate_memory_provider_database_migration_path(
                object.__getattribute__(migration, "migration_path"),
                error_type=error_type,
            )
            checksum = validate_memory_provider_database_migration_checksum(
                object.__getattribute__(migration, "checksum"),
                error_type=error_type,
            )
        except AttributeError as exc:
            raise error_type(
                "migrations must contain complete MemoryProviderDatabaseMigration values."
            ) from exc
        if migration_path in seen_paths:
            raise error_type("migration paths must be unique.")
        seen_paths.add(migration_path)
        migrations.append((migration_path, checksum))
    return tuple(migrations)


def validate_memory_provider_database_migration_path(
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise error_type("migration_path must be a canonical relative .sql path.")
    if (
        "\\" in value
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise error_type("migration_path must be a canonical relative .sql path.")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".sql" or str(path) != value:
        raise error_type("migration_path must be a canonical relative .sql path.")
    return value


def validate_memory_provider_database_migration_checksum(
    value: Any,
    *,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or _MIGRATION_CHECKSUM_PATTERN.fullmatch(value) is None:
        raise error_type("migration checksum must be 64 lowercase hexadecimal characters.")
    return value
