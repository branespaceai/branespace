"""Closed response observation for installed-product Spatial acceptance."""

from __future__ import annotations

import time
from collections.abc import Callable

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell_acceptance_phases.spatial_semantics_inventory import (
    SpatialTargetInventory,
    inventory_from_observer,
    sha256_digest,
)
from tools.web_shell_browser_support.web_shell_browser import SafariWebDriver

_WAIT_SECONDS = 20.0
_POLL_SECONDS = 0.05
_NO_RETRY_SETTLE_SECONDS = 0.35

INSTALL_SPATIAL_RESPONSE_OBSERVER_SCRIPT = r"""
if (window.__branespaceSpatialAcceptance !== undefined) return false;
const original = window.fetch.bind(window);
const state = {
  original, total: 0, baseline: 0, mode: 'capture', last: null,
  failure: null, release: null,
};
const identity = value => typeof value === 'string' && value.length > 0 &&
  value.length <= 255 && !/[\u0000-\u001f\u007f]/u.test(value);
const summarize = async response => {
  if (!(response instanceof Response)) throw new Error('http');
  if (!response.ok || response.status !== 200) {
    return {kind: 'unavailable', status: response.status, cacheNoStore: false};
  }
  if ((response.headers.get('cache-control') ?? '').toLowerCase() !== 'no-store') {
    throw new Error('cache');
  }
  const value = await response.clone().json();
  const exact = [
    'edges', 'focus_session_id', 'focus_turn_id', 'nodes', 'provider_capability_name',
    'provider_id', 'provider_plugin_id', 'schema_id', 'source_watermark', 'state',
    'truncated',
  ];
  if (value === null || typeof value !== 'object' || Array.isArray(value) ||
      Object.keys(value).sort().join(',') !== exact.sort().join(',') ||
      value.schema_id !== 'spatial.semantic_neighborhood.v1' ||
      (value.state !== 'ready' && value.state !== 'empty') ||
      value.provider_id !== 'ai.branespace.spatial.local_lexical.default' ||
      value.provider_plugin_id !== 'ai.branespace.spatial.local_lexical' ||
      value.provider_capability_name !== 'spatial.semantic_neighborhood.rank' ||
      !identity(value.focus_session_id) || !Number.isSafeInteger(value.source_watermark) ||
      value.source_watermark < 0 || typeof value.truncated !== 'boolean' ||
      !Array.isArray(value.nodes) || !Array.isArray(value.edges) ||
      value.nodes.length > 28 || value.edges.length > 12) {
    throw new Error('shape');
  }
  const nodes = new Map();
  const focus = new Set();
  for (const node of value.nodes) {
    if (node === null || typeof node !== 'object' || Array.isArray(node) ||
        !identity(node.brane_id) || !identity(node.session_id) ||
        !identity(node.turn_id) || typeof node.is_focus !== 'boolean' ||
        nodes.has(node.brane_id)) throw new Error('node');
    nodes.set(node.brane_id, node);
    if (node.is_focus) focus.add(node.brane_id);
  }
  const identities = [];
  const retained = new Set();
  value.edges.forEach((edge, index) => {
    if (edge === null || typeof edge !== 'object' || Array.isArray(edge) ||
        edge.rank !== index + 1 || edge.kind !== 'semantic_similarity' ||
        !focus.has(edge.source_brane_id)) throw new Error('edge');
    if (retained.has(edge.target_brane_id)) return;
    const target = nodes.get(edge.target_brane_id);
    if (target === undefined || target.is_focus ||
        target.session_id === value.focus_session_id) throw new Error('target');
    retained.add(edge.target_brane_id);
    identities.push([target.brane_id, target.session_id, target.turn_id]);
  });
  if ((value.state === 'empty') !== (identities.length === 0)) throw new Error('state');
  return {
    kind: 'projection', state: value.state, providerId: value.provider_id,
    providerPluginId: value.provider_plugin_id,
    capabilityName: value.provider_capability_name, cacheNoStore: true,
    nodeCount: value.nodes.length, edgeCount: value.edges.length, identities,
  };
};
window.__branespaceSpatialAcceptance = state;
window.fetch = async function(input, init) {
  const request = input instanceof Request ? input : null;
  const target = new URL(request?.url ?? String(input), location.href);
  const method = String(init?.method ?? request?.method ?? 'GET').toUpperCase();
  if (method !== 'POST' ||
      target.pathname !== '/api/v1/spatial-semantic-neighborhoods/query') {
    return original(input, init);
  }
  state.total += 1;
  const response = await original(input, init);
  try {
    state.last = await summarize(response);
    state.failure = null;
  } catch {
    state.last = null;
    state.failure = 'closed_projection_summary_failed';
  }
  if (state.mode === 'hold_reject') {
    await new Promise(resolve => { state.release = resolve; });
    state.release = null;
    state.mode = 'capture';
    throw new TypeError('acceptance spatial response loss');
  }
  if (state.mode === 'malformed') {
    state.mode = 'capture';
    return new Response('{"schema_id":"invalid"}', {
      status: 200,
      headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
    });
  }
  return response;
};
return true;
"""

CONFIGURE_SPATIAL_RESPONSE_OBSERVER_SCRIPT = r"""
const state = window.__branespaceSpatialAcceptance;
const mode = arguments[0];
if (state === undefined || state.release !== null ||
    !['capture', 'hold_reject', 'malformed'].includes(mode)) return false;
state.baseline = state.total;
state.mode = mode;
state.last = null;
state.failure = null;
return true;
"""

SPATIAL_RESPONSE_OBSERVER_SNAPSHOT_SCRIPT = r"""
const state = window.__branespaceSpatialAcceptance;
if (state === undefined) return null;
return {
  count: state.total - state.baseline, pending: state.release !== null,
  mode: state.mode, failure: state.failure, last: state.last,
};
"""

RELEASE_SPATIAL_RESPONSE_OBSERVER_SCRIPT = r"""
const state = window.__branespaceSpatialAcceptance;
if (state === undefined || state.mode !== 'hold_reject' ||
    typeof state.release !== 'function') return false;
state.release();
return true;
"""

SPATIAL_OBSERVER_SCRIPTS = (
    INSTALL_SPATIAL_RESPONSE_OBSERVER_SCRIPT,
    CONFIGURE_SPATIAL_RESPONSE_OBSERVER_SCRIPT,
    SPATIAL_RESPONSE_OBSERVER_SNAPSHOT_SCRIPT,
    RELEASE_SPATIAL_RESPONSE_OBSERVER_SCRIPT,
)


class SpatialResponseObserver:
    """Observe one closed, validated Spatial projection request at a time."""

    def __init__(self, driver: SafariWebDriver) -> None:
        self._driver = driver

    def install(self) -> None:
        if self._driver.execute_script(INSTALL_SPATIAL_RESPONSE_OBSERVER_SCRIPT) is not True:
            raise WebShellAcceptanceError("Spatial response observer was not installed")

    def configure(self, mode: str) -> None:
        if (
            self._driver.execute_script(
                CONFIGURE_SPATIAL_RESPONSE_OBSERVER_SCRIPT,
                arguments=(mode,),
            )
            is not True
        ):
            raise WebShellAcceptanceError("Spatial response observer was not reset")

    def wait_projection(self, *, expected_state: str) -> SpatialTargetInventory | None:
        snapshot = self._wait_value(
            self._if_settled,
            label="semantic-neighborhood response",
        )
        return inventory_from_observer(snapshot, expected_state=expected_state)

    def wait_held_projection(self) -> None:
        snapshot = self._wait_value(
            self._if_pending,
            label="held semantic-neighborhood response",
        )
        inventory_from_observer(snapshot, expected_state="ready", pending=True)

    def release_held_projection(self) -> None:
        if self._driver.execute_script(RELEASE_SPATIAL_RESPONSE_OBSERVER_SCRIPT) is not True:
            raise WebShellAcceptanceError("Spatial held response was not released")

    def require_no_retry(self, *, expected_count: int) -> str:
        time.sleep(_NO_RETRY_SETTLE_SECONDS)
        snapshot = self._snapshot()
        if snapshot.get("count") != expected_count or snapshot.get("pending") is not False:
            raise WebShellAcceptanceError("Spatial semantic query was automatically retried")
        return sha256_digest(canonical_json_bytes({"request_count": expected_count}))

    def require_unavailable_or_absent(self) -> int:
        """Accept no query or one closed 503 after real provider removal."""

        time.sleep(_NO_RETRY_SETTLE_SECONDS)
        snapshot = self._snapshot()
        count = snapshot.get("count")
        if type(count) is not int or count not in {0, 1}:
            raise WebShellAcceptanceError("Spatial provider-loss query count is invalid")
        if count == 1:
            last = snapshot.get("last")
            if (
                type(last) is not dict
                or last.get("kind") != "unavailable"
                or last.get("status") != 503
            ):
                raise WebShellAcceptanceError("Spatial provider loss was not a closed 503")
        return count

    def _if_settled(self) -> dict[str, object] | None:
        snapshot = self._snapshot()
        if snapshot.get("failure") is not None:
            return snapshot
        return snapshot if snapshot.get("count") == 1 and snapshot.get("last") else None

    def _if_pending(self) -> dict[str, object] | None:
        snapshot = self._snapshot()
        return snapshot if snapshot.get("count") == 1 and snapshot.get("pending") else None

    def _snapshot(self) -> dict[str, object]:
        return self._mapping(
            self._driver.execute_script(SPATIAL_RESPONSE_OBSERVER_SNAPSHOT_SCRIPT),
            label="Spatial response observer",
        )

    def _wait_value(self, supplier: Callable[[], object], *, label: str) -> object:
        deadline = time.monotonic() + _WAIT_SECONDS
        while True:
            found = supplier()
            if found is not None:
                return found
            if time.monotonic() >= deadline:
                raise WebShellAcceptanceError(f"Spatial {label} timed out")
            time.sleep(_POLL_SECONDS)

    @staticmethod
    def _mapping(value: object, *, label: str) -> dict[str, object]:
        if type(value) is not dict or any(type(name) is not str for name in value):
            raise WebShellAcceptanceError(f"{label} observation is invalid")
        return value


__all__ = (
    "CONFIGURE_SPATIAL_RESPONSE_OBSERVER_SCRIPT",
    "INSTALL_SPATIAL_RESPONSE_OBSERVER_SCRIPT",
    "RELEASE_SPATIAL_RESPONSE_OBSERVER_SCRIPT",
    "SPATIAL_OBSERVER_SCRIPTS",
    "SPATIAL_RESPONSE_OBSERVER_SNAPSHOT_SCRIPT",
    "SpatialResponseObserver",
)
