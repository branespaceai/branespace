"""Read-only presentation of the provider retained by this running Core."""

import json

from branespace.app.runtime.inspection.storage import require_selected_core_ready
from branespace.app.runtime.storage.selection import SelectedCoreStorage
from branespace.app.runtime.storage_setup.profiles import binding_profile
from branespace.bootstrap.storage.destination import read_destination
from branespace.surfaces.http.features.substrate_inspection.contracts import (
    CoreStorageDetail,
    CoreStorageProjection,
)


class AppCoreStorageReader:
    def __init__(self, selected: SelectedCoreStorage) -> None:
        self._selected = selected
        # Reuse the adapter's inert non-secret field declarations. Inspection
        # neither discovers another provider nor acquires setup authority.
        self._fields = binding_profile(selected.home, selected.binding).fields or ()

    def inspect(self) -> CoreStorageProjection:
        selected = self._selected
        binding = selected.binding
        if binding.destination_digest is None:
            details = (
                CoreStorageDetail("Database file", str(selected.home / binding.destination)),
            )
        else:
            destination = json.loads(read_destination(selected.home, binding.destination_digest))
            values = {
                field.key: destination.get(field.key, field.default) for field in self._fields
            }
            rows = []
            for field in self._fields:
                if field.when and values.get(field.when[0]) != field.when[1]:
                    continue
                value = values[field.key]
                field.require_value(value)
                if field.kind == "certificate":
                    rows.append(
                        CoreStorageDetail(field.label, "Configured" if value else "Not set")
                    )
                elif value != "":
                    display = dict(field.choices).get(value, str(value))
                    rows.append(CoreStorageDetail(field.label, display, field.help))
            details = tuple(rows)
        try:
            require_selected_core_ready(selected.conversation_storage())
        except Exception:
            available = False
        else:
            available = True
        return CoreStorageProjection(
            engine=selected.engine,
            provider_id=binding.provider_id,
            profile=binding.profile,
            available=available,
            home=str(selected.home),
            store_id=binding.store_id,
            history_id=binding.history_id,
            selection_revision=binding.selection_revision,
            details=details,
        )
