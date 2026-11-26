"""Shell Send-time HTTP preparation on the restored home, before its queued POST.

The fixed fixture has ready Run controls and no typed native read arguments.
Routing captures its selected router locally; only fixed tools have a known
destination to refresh before submission (queue/capture.ts). No UI readiness
hint is seeded, so its first Send performs the complete current metadata check.
"""

from time import time_ns
from urllib.parse import quote

PROFILES = "/api/v1/agent-run-sequential-function-tool-composition-presets"
SOURCES = "/api/v1/agent-tool-remote-sources"


def prepare_send(fixture, metadata, *, scenario, headers):
    if scenario != "fixed_tools":
        return
    # The queued turn owns its submission key. Catalog reads reject that
    # header; catalog refresh has its separate key in the JSON command.
    headers = {key: value for key, value in headers.items() if key.lower() != "idempotency-key"}
    preset_id = metadata["scenarios"]["tool_preset_id"]
    revision = metadata["scenarios"]["tool_revision"]

    def get(path, *, params=None):
        return _body(fixture.client.get(path, headers=headers, params=params))

    def profile():
        result = get(PROFILES + "/" + quote(preset_id, safe=""))
        if (result["preset_id"], result["revision"], result["status"]) != (
            preset_id,
            revision,
            "active",
        ):
            raise RuntimeError("Send preparation found a changed Profile.")
        return result

    before = profile()
    targets = tuple(
        dict.fromkeys(
            (binding["source_id"], binding["connection_id"])
            for binding in before["function_tool_bindings"]
            if binding["source_class"] == "remote_mcp"
        )
    )
    for index, (source_id, connection_id) in enumerate(targets):
        path = SOURCES + "/" + quote(source_id, safe="")
        query = dict(connection_id=connection_id)
        latest = get(path + "/catalog-operations", params=query)["operation"]
        if _fresh(latest):
            continue
        if latest is not None and (
            latest["status"] not in ("observed", "rejected")
            or latest["dispatch_status"] == "unknown"
            or latest["diagnostic_code"] == "credential_reflection_blocked"
        ):
            raise RuntimeError("Send preparation cannot retry an uncertain catalog.")
        access = get(path + "/catalog-authority", params=query)
        if (
            access["grant_status"] != "active"
            or access["grant_revision"] is None
            or access["expires_in_seconds"] <= 0
        ):
            raise RuntimeError("Send preparation requires user action.")
        profile()
        observed = _body(
            fixture.client.post(
                path + "/catalog-operations",
                headers=headers,
                json={
                    **query,
                    "authority_requirement_id": access["authority_requirement_id"],
                    "expected_selection_revision": access["selection_revision"],
                    "expected_grant_revision": access["grant_revision"],
                    "idempotency_key": f"fixed-send-catalog-{index}",
                },
            )
        )
        if not _fresh(observed):
            raise RuntimeError("Send preparation did not confirm its one catalog refresh.")
    after = profile()
    if after["function_tool_binding_set_digest"] != before["function_tool_binding_set_digest"]:
        raise RuntimeError("Send preparation found changed tool bindings.")


def _body(response):
    if response.status_code != 200:
        raise RuntimeError(f"Send preparation HTTP status {response.status_code}.")
    return response.json()


def _fresh(operation):
    return (
        operation is not None
        and operation["status"] == "observed"
        and operation["dispatch_status"] != "unknown"
        and type(operation["expires_at_epoch_ms"]) is int
        and operation["expires_at_epoch_ms"] > time_ns() // 1_000_000 + 60_000
    )
