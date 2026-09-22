"""Compose explicit response-construction selection with canonical Setting custody."""

from contextlib import closing
from dataclasses import dataclass

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.settings.canonical_setting import (
    CanonicalSettingRevisionConflict,
)
from branespace.data_layer.sqlite.substrate.settings.legacy_agent_run_defaults import (
    require_no_legacy_agent_run_defaults,
)
from branespace.data_layer.sqlite.substrate.settings.response_construction_selection import (
    SQLiteResponseConstructionSelectionStore,
)
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
    response_construction_selection_from_value,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy

_COMMAND = "kernel.response_construction.selection.replace"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))


class ResponseConstructionSelectionUnavailable(RuntimeError):
    pass


class ResponseConstructionSelectionRejected(ResponseConstructionSelectionUnavailable):
    pass


class ResponseConstructionSelectionConflict(ResponseConstructionSelectionUnavailable):
    pass


class ResponseConstructionSelectionOutcomeUnknown(ResponseConstructionSelectionUnavailable):
    pass


@dataclass(frozen=True, slots=True)
class ResponseConstructionSelectionSnapshot:
    revision: int | None
    selection: ResponseConstructionSelection


def _snapshot(setting, revision):
    return ResponseConstructionSelectionSnapshot(
        revision,
        ResponseConstructionSelection()
        if setting is None
        else response_construction_selection_from_value(setting.value),
    )


def inspect_response_construction_selection(*, home):
    try:
        with closing(connect_readonly_database(database_path(resolve_home(home)))) as db:
            current = SQLiteResponseConstructionSelectionStore(db).get_current()
            if current[0] is None:
                require_no_legacy_agent_run_defaults(db)
            return _snapshot(*current)
    except Exception:
        raise ResponseConstructionSelectionUnavailable(
            "response_construction_selection_unavailable"
        ) from None


def replace_response_construction_selection(
    *, home, expected_revision, operator_provider_ids, command_origin
):
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = response_construction_selection_from_value(
            {"operator_provider_ids": operator_provider_ids}
        )
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= 2**53 - 1
        ):
            raise ValueError
    except Exception:
        raise ResponseConstructionSelectionRejected(
            "response_construction_selection_invalid"
        ) from None
    committed = False
    try:
        with closing(connect_existing_database(database_path(resolve_home(home)))) as db:
            store = SQLiteResponseConstructionSelectionStore(db)
            if store.get_current()[0] is None:
                require_no_legacy_agent_run_defaults(db)
            result = store.replace(
                expected_revision=expected_revision,
                value=owned.value(),
                require_valid_current=response_construction_selection_from_value,
            )
            committed = True
            return _snapshot(*result)
    except CanonicalSettingRevisionConflict:
        raise ResponseConstructionSelectionConflict(
            "response_construction_selection_revision_conflict"
        ) from None
    except TransactionOutcomeUnknownError:
        raise ResponseConstructionSelectionOutcomeUnknown(
            "response_construction_selection_outcome_unknown"
        ) from None
    except Exception:
        if committed:
            raise ResponseConstructionSelectionOutcomeUnknown(
                "response_construction_selection_outcome_unknown"
            ) from None
        raise ResponseConstructionSelectionUnavailable(
            "response_construction_selection_unavailable"
        ) from None
