from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from tests.support.architecture.import_references import import_references
from tests.support.architecture.paths import PROJECT_ROOT

_SNAPSHOT_ROOTS = (
    PROJECT_ROOT / "tests/fixtures/plugin_catalog/provider.openai",
    PROJECT_ROOT / "tests/fixtures/plugin_catalog/provider.ollama",
)

_DEFAULT_EXEMPT_PATHS = frozenset(
    {
        Path(__file__).resolve(),
        (
            PROJECT_ROOT
            / "tests/architecture/models/inference/test_provider_runtime_architecture.py"
        ).resolve(),
        (
            PROJECT_ROOT / "tests/architecture/models/inference/"
            "test_provider_snapshot_provenance_architecture.py"
        ).resolve(),
        (PROJECT_ROOT / "tools/compatibility/provider_snapshot_provenance.py").resolve(),
    }
)

_FORBIDDEN_IMPORT_PREFIXES = (
    "tests.support.models.openai_runtime",
    "tests.support.models.ollama_inference_runtime",
    "tests.support.models.ollama_embedding_runtime",
    "openai_provider",
    "ollama_provider",
    "branespace_openai_http_transport",
    "branespace_ollama_http_transport",
)

_FORBIDDEN_SOURCE_TOKENS = (
    "openai_provider.py",
    "ollama_provider.py",
    "branespace_openai_http_transport.py",
    "branespace_ollama_http_transport.py",
    "load_openai_provider_module",
    "load_ollama_provider_module",
    "patched_snapshot_openai_transport",
    "patched_snapshot_ollama_transport",
    "RuntimeArtifactModuleLoader.exec_module",
)


def provider_private_reference_offenders(
    paths: Iterable[Path] | None = None,
) -> tuple[str, ...]:
    candidates = tuple(paths) if paths is not None else _default_python_paths()
    offenders: list[str] = []
    for candidate in candidates:
        path = candidate.resolve()
        if paths is None and _is_exempt(path):
            continue
        source = path.read_text(encoding="utf-8", errors="ignore")
        display = _display_path(path)
        for reference in import_references(path):
            if any(
                reference.module_name == prefix or reference.module_name.startswith(prefix + ".")
                for prefix in _FORBIDDEN_IMPORT_PREFIXES
            ):
                offenders.append(
                    f"{display} imports private provider module "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        for token in _FORBIDDEN_SOURCE_TOKENS:
            if token in source:
                offenders.append(f"{display} references private provider token {token}")
    return tuple(sorted(set(offenders)))


def _default_python_paths() -> tuple[Path, ...]:
    paths: list[Path] = []
    for root in (
        PROJECT_ROOT / "branespace",
        PROJECT_ROOT / "tests",
        PROJECT_ROOT / "tools",
    ):
        paths.extend(path for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts)
    return tuple(paths)


def _is_exempt(path: Path) -> bool:
    if path in _DEFAULT_EXEMPT_PATHS:
        return True
    return any(path.is_relative_to(root.resolve()) for root in _SNAPSHOT_ROOTS)


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return path.name
