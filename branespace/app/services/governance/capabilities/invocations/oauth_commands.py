"""Host lifetime brackets for exact fixed OAuth commands, with no native handles."""

import time

from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_observed_runtime_sources,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_commands import (
    DispatchDirectResource,
    ReserveDirectResource,
    SettleDirectResource,
)


def execute_direct_command(owner, operation, *, normalized, values):
    """Retain mounted-source custody around the selected adapter's fixed write."""
    owner._require_open()
    environment = owner._direct_environment
    if (
        environment is None
        or owner._pre_handler_check is not None
        or time.monotonic_ns() >= owner.deadline_ns
        or values["base"] != owner.base
    ):
        raise ValueError("oauth_direct_fixed_command_unavailable")
    if operation == "reserve":
        if set(values) != {"base", "reservation"} or normalized is not None:
            raise ValueError("oauth_direct_fixed_reservation_invalid")
        command = ReserveDirectResource(values["base"], values["reservation"])
    else:
        if values["expected"] != owner.record or owner.record is None:
            raise ValueError("oauth_direct_fixed_receipt_changed")
        if operation == "mark_dispatch":
            if (
                set(values) != {"base", "expected", "protected_resource_dispatch"}
                or normalized is not None
            ):
                raise ValueError("oauth_direct_fixed_dispatch_invalid")
            command = DispatchDirectResource(
                values["base"],
                owner.record.events,
                values["protected_resource_dispatch"],
            )
        elif operation == "settle":
            if set(values) != {"base", "expected", "settlement"} or values["settlement"] != {
                "state": "succeeded",
                "diagnostic_code": None,
                "response_admission_digest": None,
            }:
                raise ValueError("oauth_direct_fixed_settlement_invalid")
            command = SettleDirectResource(values["base"], owner.record.events, normalized)
        else:
            raise ValueError("oauth_direct_fixed_command_unavailable")
    owner.scope._run_while_active(lambda: None)
    with _borrow_observed_runtime_sources(
        home=owner.prepared.preparation.app_home,
        plugin_source_roots=owner.prepared.plugin_source_roots,
        mounted_runtime=owner.mounted,
        runtime=owner.runtime,
    ) as borrowed:
        if (
            borrowed.history != environment.source.runtime_history
            or borrowed.cursor != environment.source.runtime_cursor
            or borrowed.plugin_ids != environment.source.publication_plugin_ids
        ):
            raise ValueError("oauth_direct_fixed_publication_changed")
        borrowed.require_current()
        result = owner._resource_owner.execute_command(command, environment=environment)
        borrowed.require_current()
        owner._require_open()
        owner.scope._run_while_active(lambda: None)
        return result
