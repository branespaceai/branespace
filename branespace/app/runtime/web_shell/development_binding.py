"""Pin the explicitly selected development Shell to the home's browser identity."""

from pathlib import Path
from urllib.parse import urlsplit

from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata,
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
)


def prepare_development_shell_binding(
    *, app_home: Path, shell_url: str
) -> InstalledRuntimeMetadata:
    """Reuse v2 custody without claiming an installed supervisor or rebind."""

    try:
        parsed = urlsplit(shell_url)
        port = parsed.port
    except ValueError:
        raise InstalledRuntimeMetadataError("development Shell origin is invalid.") from None
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or parsed.netloc != f"127.0.0.1:{port}"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise InstalledRuntimeMetadataError(
            "development Shell requires an exact http://127.0.0.1:<port> origin."
        )
    existing = load_installed_runtime_metadata(app_home)
    if existing is not None:
        if existing.shell_port != port:
            raise InstalledRuntimeMetadataError(
                "the selected Shell origin differs from this home's saved origin; "
                "use the saved port or explicit origin-rebind recovery."
            )
        return existing
    return persist_installed_runtime_metadata(
        app_home, InstalledRuntimeMetadata.create(shell_port=port)
    )
