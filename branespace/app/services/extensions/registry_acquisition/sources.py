"""Resolve only currently installed receipt-backed sources; never scan caches."""

from pathlib import Path

from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.runtime.registry_acquisition.profile import AcquisitionRejected
from branespace.kernel.services.extensions.registry_acquisition.facts import read_state

from .commands import receipt_release


def _source_states(session):
    after = None
    while True:
        page = session.registry_sources.list_records(
            limit=100, after_source_id=after, include_deleted=True
        )
        for source in page:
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
        matches = [
            (source, state.receipts[(record.plugin_id, record.version)])
            for source, state in states
            if (record.plugin_id, record.version) in state.receipts
            and state.receipts[(record.plugin_id, record.version)]["source_root"]
            == record.source_root
            and state.receipts[(record.plugin_id, record.version)]["manifest_path"]
            == record.manifest_path
        ]
        if not matches:
            raise AcquisitionRejected(
                "An installed registry source has no canonical acquisition receipt."
            )
        source, receipt = matches[0]
        receipt_release(home, source, receipt)
        acquired.append(Path(record.source_root))
    return tuple(dict.fromkeys((*roots, *acquired)))
