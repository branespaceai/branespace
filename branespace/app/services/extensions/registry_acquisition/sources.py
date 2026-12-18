"""Resolve installed sources and their verified predecessors from receipts only."""

import platform
import sys
from pathlib import Path

from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.runtime.registry_acquisition.profile import (
    MAX_RELEASE,
    PROFILE,
    AcquisitionRejected,
    digest,
    release_document,
)
from branespace.app.services.extensions.registry.contracts import is_official_plugin_registry
from branespace.kernel.services.extensions.registry_acquisition.facts import read_state
from branespace.release_identity import (
    REGISTRY_CORE_BASELINE,
    REGISTRY_CORE_COMPATIBILITY,
    __version__,
)

# SHA-256 of the existing official TUF bootstrap, independent of user-selected roots.
OFFICIAL_ROOT_SHA256 = "484c9c34471559f54b74294570343a7c31931a7a17bf876e91c1417b479d3eab"


def require_compatible(release, source):
    value = release["compatibility"]
    document = source.document
    supported = (__version__,)
    if release["profile"] == PROFILE and is_official_plugin_registry(
        document.kind, document.registry_id, document.api_base_url
    ):
        supported = (REGISTRY_CORE_BASELINE, REGISTRY_CORE_COMPATIBILITY)
    machine = platform.machine()
    architecture = {"aarch64": "arm64", "ARM64": "arm64", "AMD64": "x86_64"}.get(machine, machine)
    if (
        value["coreVersion"] not in supported
        or value["python"] != f"{sys.version_info.major}.{sys.version_info.minor}"
        or sys.platform not in value["platforms"]
        or architecture not in value["architectures"]
    ):
        raise AcquisitionRejected(
            "This release does not declare compatibility with the current Core, Python or host."
        )


def receipt_release(home, source, receipt):
    custody = PackageCustody(home)
    raw = custody.blob(receipt["release_sha256"], MAX_RELEASE)
    release = release_document(
        raw,
        registry_id=source.document.registry_id,
        plugin_id=receipt["plugin_id"],
        version=receipt["version"],
    )
    root = custody.source_root(receipt["package_sha256"])
    if (
        str(root) != receipt["source_root"]
        or str(root / release["pluginId"] / "plugin.json") != receipt["manifest_path"]
        or release["package"]["sha256"] != receipt["package_sha256"]
        or release["manifestSha256"] != receipt["manifest_sha256"]
    ):
        raise AcquisitionRejected("Canonical receipt disagrees with local package custody.")
    custody.verify_tree(release)
    return release


def _source_states(session, *, official=False):
    after = None
    while True:
        page = session.registry_sources.list_records(
            limit=100, after_source_id=after, include_deleted=not official
        )
        for source in page:
            doc = source.document
            if not official or (
                doc.enabled
                and is_official_plugin_registry(doc.kind, doc.registry_id, doc.api_base_url)
            ):
                yield source, read_state(session, source)
        if len(page) < 100:
            return
        after = page[-1].source_id


def same_plugin_release_source(home, session, original, active):
    """Local updates retain their source path. Registry package paths change with their bytes."""
    paths = (original.get("manifest_path"), active.get("manifest_path"))
    if not all(isinstance(path, str) and path for path in paths):
        return False
    if paths[0] == paths[1]:
        return True
    custody = PackageCustody(home)
    if not all(Path(path).is_relative_to(custody.root / "packages") for path in paths):
        return False
    return any(
        state.history_id == session.admitted_history.history_id
        and _has_release_receipt(state, custody, original)
        and _has_release_receipt(state, custody, active)
        for _, state in _source_states(session)
    )


def _has_release_receipt(state, custody, activation):
    plugin_id = activation["plugin_id"]
    receipt = state.receipts.get((plugin_id, activation["version"]))
    if receipt is None or receipt["manifest_path"] != activation["manifest_path"]:
        return False
    root = custody.source_root(receipt["package_sha256"])
    return receipt["source_root"] == str(root) and receipt["manifest_path"] == str(
        root / plugin_id / "plugin.json"
    )


def previous_manifest_path(home, session, original, version):
    """Locate inert evidence only. The caller must match the saved activation digest."""
    plugin_id = original["plugin_id"]
    installed = session.lifecycle.get(plugin_id)
    if installed is None or installed.version != version:
        return None
    custody = PackageCustody(home)
    path = Path(installed.manifest_path)
    if not path.is_relative_to(custody.root):
        # Source checkouts replace plugin.json in place. A previous manifest
        # beside it is never discovered, staged or executed as a second plugin.
        if installed.manifest_path != original["manifest_path"] or path.name != "plugin.json":
            return None
        digest = original["manifest_digest"].removeprefix("sha256:")
        return path.with_name(f"settings-{digest}.json")

    history_id = session.history.current().history_id
    for source, state in _source_states(session):
        if state.history_id != history_id or not _has_release_receipt(state, custody, original):
            continue
        current = state.receipts.get((plugin_id, version))
        if (
            current is None
            or current["manifest_path"] != installed.manifest_path
            or current["source_root"] != installed.source_root
        ):
            continue
        receipt = state.receipts[plugin_id, original["version"]]
        receipt_release(home, source, receipt)
        return Path(receipt["manifest_path"])
    return None


def _matching_receipts(record, states):
    for source, state in states:
        receipt = state.receipts.get((record.plugin_id, record.version))
        if (
            receipt is not None
            and receipt["source_root"] == record.source_root
            and receipt["manifest_path"] == record.manifest_path
        ):
            yield source, receipt


def official_receipts(session, records):
    """Only current installed paths from the host-pinned, enabled official source."""
    if not records:
        return {}
    history = session.history.current().history_id
    for source, state in _source_states(session, official=True):
        if (
            state.history_id == history
            and state.bootstrap
            and digest(state.bootstrap) == OFFICIAL_ROOT_SHA256
        ):
            return {
                record.manifest_path: pair
                for record in records
                for pair in _matching_receipts(record, ((source, state),))
            }
    return {}


def has_installed_registry_receipt(session, custody, record):
    root = Path(record.source_root)
    if not root.is_relative_to(custody.root / "packages"):
        return False
    current_history = session.history.current().history_id
    states = (
        (source, state)
        for source, state in _source_states(session)
        if state.history_id == current_history
    )
    return any(
        custody.source_root(receipt["package_sha256"]) == root
        for _, receipt in _matching_receipts(record, states)
    )


def acquired_source_roots(home: Path, roots, *, storage_provider):
    owned = PackageCustody(home).root / "packages"
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        installed = tuple(
            record
            for record in session.lifecycle.list_records()
            if Path(record.source_root).is_relative_to(owned)
        )
        if not installed:
            return tuple(roots)
        states = list(_source_states(session))
    acquired = []
    for record in installed:
        matches = list(_matching_receipts(record, states))
        if not matches:
            raise AcquisitionRejected(
                "An installed registry source has no canonical acquisition receipt."
            )
        source, receipt = matches[0]
        receipt_release(home, source, receipt)
        acquired.append(Path(record.source_root))
    return tuple(dict.fromkeys((*roots, *acquired)))
