"""Resolve only currently installed receipt-backed sources; never scan caches."""

from pathlib import Path

from branespace.app.runtime.registry_acquisition.custody import PackageCustody
from branespace.app.runtime.registry_acquisition.profile import AcquisitionRejected
from branespace.kernel.services.extensions.registry_acquisition.facts import read_state

from .commands import receipt_release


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
        sources, after = [], None
        while True:
            page = session.registry_sources.list_records(
                limit=100, after_source_id=after, include_deleted=True
            )
            sources.extend(page)
            if len(page) < 100:
                break
            after = page[-1].source_id
        states = [(source, read_state(session, source)) for source in sources]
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
