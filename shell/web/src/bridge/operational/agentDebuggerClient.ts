import type {
  AgentDebuggerCapture, AgentDebuggerCaptureResult, AgentDebuggerCaptureState, AgentDebuggerGraphData,
  AgentDebuggerOperations, AgentDebuggerOverview, AgentDebuggerRequest, AgentDebuggerSelection,
} from "../../contracts/agents/agentDebugger";
import { requireExactRecord } from "../agents/agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const ROOT = "/api/v1/agent-debugger/profiles";
const MAX_RESPONSE_BYTES = 4_194_304;
const encoder = new TextEncoder();
const invalid = () => { throw new TypeError("Agent debugger projection is invalid or no longer current."); };
const exact = requireExactRecord;

/** Sensitive reads and commands remain bound to the same active Shell presenter. */
export function createAgentDebuggerOperations(client: TrustedRouteClient, currentPresenterId: () => string): AgentDebuggerOperations {
  async function perform<T>(options: AgentDebuggerSelection, method: "get" | "put" | "post", suffix: string,
    body: Record<string, unknown> | undefined, parse: (value: unknown) => T): Promise<T> {
    selection(options);
    if (options.signal?.aborted) throw new DOMException("Debugger request cancelled.", "AbortError");
    const presenter = id(currentPresenterId());
    const path = `${ROOT}/${encodeURIComponent(options.presetId)}${suffix}`;
    const request = { signal: options.signal, maxResponseBytes: MAX_RESPONSE_BYTES,
      headers: { "Branespace-Presenter-Session-Id": presenter } };
    let value: unknown;
    try {
      value = method === "get"
        ? await client.get(`${path}?${new URLSearchParams({ expected_revision: options.expectedRevision })}`, request)
        : await client[method](path, { ...request, body: { expected_revision: options.expectedRevision, ...body } });
      if (options.signal?.aborted || id(currentPresenterId()) !== presenter) invalid();
      const result = parse(value);
      if (encoder.encode(JSON.stringify(value)).byteLength > MAX_RESPONSE_BYTES) invalid();
      return result;
    } catch (error) {
      if (method !== "get") throw new Error("The capture change outcome is unknown. Refresh to inspect its state; nothing was retried.");
      throw error;
    }
  }
  return Object.freeze({
    inspectProfile(options) {
      return perform(options, "get", "", undefined, value => overview(value, options));
    },
    inspectRequest(options) {
      const move = id(options.moveId);
      return perform(options, "get", `/requests/${encodeURIComponent(move)}`, undefined, value => request(value, options));
    },
    setCapture(options) {
      if (typeof options.enabled !== "boolean") return Promise.reject(new TypeError("Capture selection is invalid."));
      return perform(options, "put", "/capture", { enabled: options.enabled }, value => captureResult(value, options));
    },
    clearCapture(options) {
      return perform(options, "post", "/clear", {}, value => captureResult(value, options));
    },
  } satisfies AgentDebuggerOperations);
}

function selection(value: AgentDebuggerSelection) {
  if (!/^preset_[0-9a-f]{32}$/.test(value.presetId)) invalid();
  revision(value.expectedRevision);
}
function revision(value: unknown): string { const result = id(value); if (!/^rev_[0-9a-f]{32}$/.test(result)) invalid(); return result; }
function string(value: unknown, maximum = 512, allowEmpty = false): string {
  if (typeof value !== "string" || (!allowEmpty && !value.length) || Array.from(value).length > maximum ||
    /[\uD800-\uDFFF]/u.test(value)) invalid();
  return value as string;
}
function id(value: unknown): string {
  const result = string(value);
  if (result !== result.trim() || /[\u0000-\u001F\u007F]/u.test(result)) invalid();
  return result;
}
function nullable(value: unknown, parse: (value: unknown) => string = id): string | null { return value === null ? null : parse(value); }
function integer(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < min || value > max) invalid();
  return value as number;
}
function boolean(value: unknown): boolean { if (typeof value !== "boolean") invalid(); return value as boolean; }
function list(value: unknown, maximum: number): unknown[] { if (!Array.isArray(value) || value.length > maximum) invalid(); return value as unknown[]; }
function timestamp(value: unknown): string {
  const result = string(value, 64);
  if (!/^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/u.test(result) || !Number.isFinite(Date.parse(result))) invalid();
  return result;
}
function state(value: unknown): AgentDebuggerCaptureState {
  if (value !== "captured" && value !== "omitted" && value !== "not_captured") invalid();
  return value as AgentDebuggerCaptureState;
}
function distinct(values: readonly string[]) { if (new Set(values).size !== values.length) invalid(); }
function correlated(value: Record<string, unknown>, owner: AgentDebuggerSelection) {
  if (value.schema_version !== 1 || value.preset_id !== owner.presetId || value.profile_revision !== owner.expectedRevision) invalid();
}

function capture(value: unknown): AgentDebuggerCapture {
  const data = exact(value, ["enabled", "enabled_until", "ttl_seconds", "max_snapshot_bytes", "max_total_bytes", "max_snapshots", "captured_requests"]);
  const enabled = boolean(data.enabled), enabledUntil = nullable(data.enabled_until, timestamp);
  if (enabled !== (enabledUntil !== null) || data.ttl_seconds !== 900 || data.max_snapshot_bytes !== 1_048_576 ||
    data.max_total_bytes !== 16_777_216 || data.max_snapshots !== 64) invalid();
  return { enabled, enabledUntil, ttlSeconds: 900, maxSnapshotBytes: 1_048_576, maxTotalBytes: 16_777_216,
    maxSnapshots: 64, capturedRequests: integer(data.captured_requests, 0, 64) };
}
function captureResult(value: unknown, owner: AgentDebuggerSelection): AgentDebuggerCaptureResult {
  const data = exact(value, ["schema_version", "preset_id", "profile_revision", "capture"]);
  correlated(data, owner);
  return { schemaVersion: 1, presetId: owner.presetId, profileRevision: owner.expectedRevision, capture: capture(data.capture) };
}

function graph(value: unknown): AgentDebuggerGraphData {
  const data = exact(value, ["nodes", "edges"]);
  const nodes = list(data.nodes, 512).map(value => {
    const node = exact(value, ["id", "label", "kind", "owner_plugin_id", "source_revision", "content_state", "content", "content_format", "details"]);
    if (!["captured", "not_captured", "metadata"].includes(node.content_state as string) ||
      !["text", "json", "none"].includes(node.content_format as string) ||
      (node.content === null) !== (node.content_format === "none") ||
      (node.content_state === "captured" && node.content === null) ||
      (node.content_state === "not_captured" && node.content !== null)) invalid();
    const content = nullable(node.content, value => string(value, 1_048_576, true));
    if (content !== null && encoder.encode(content).byteLength > 1_048_576) invalid();
    if (node.content_format === "json" && content !== null) { try { JSON.parse(content); } catch { invalid(); } }
    return { id: id(node.id), label: string(node.label), kind: string(node.kind, 128), ownerPluginId: nullable(node.owner_plugin_id),
      sourceRevision: nullable(node.source_revision), contentState: node.content_state as "captured" | "not_captured" | "metadata",
      content, contentFormat: node.content_format as "text" | "json" | "none",
      details: list(node.details, 64).map(value => { const fact = exact(value, ["label", "value"]);
        return { label: string(fact.label), value: string(fact.value, 4_096, true) }; }) };
  });
  distinct(nodes.map(node => node.id));
  const ids = new Set(nodes.map(node => node.id));
  const edges = list(data.edges, 1_024).map(value => {
    const edge = exact(value, ["source", "target", "label"]), source = id(edge.source), target = id(edge.target);
    if (!ids.has(source) || !ids.has(target)) invalid();
    return { source, target, label: string(edge.label) };
  });
  return { nodes, edges };
}

function overview(value: unknown, owner: AgentDebuggerSelection): AgentDebuggerOverview {
  const data = exact(value, ["schema_version", "profile", "capture", "configured_graph", "history_limit", "runs"]);
  const profile = exact(data.profile, ["preset_id", "revision", "display_name", "execution_profile"]);
  if (data.schema_version !== 1 || data.history_limit !== 20 || profile.preset_id !== owner.presetId || profile.revision !== owner.expectedRevision) invalid();
  const runs = list(data.runs, 20).map(value => {
    const run = exact(value, ["run_id", "job_id", "session_id", "turn_id", "profile_revision", "created_at", "rounds_limited", "rounds"]);
    const profileRevision = revision(run.profile_revision);
    const rounds = list(run.rounds, 256).map(value => {
      const round = exact(value, ["move_id", "ordinal", "created_at", "capture_state", "reason"]);
      return { moveId: id(round.move_id), ordinal: integer(round.ordinal, 1), createdAt: timestamp(round.created_at),
        captureState: state(round.capture_state), reason: nullable(round.reason, value => string(value, 4_096, true)) };
    });
    distinct(rounds.map(round => round.moveId));
    return { runId: id(run.run_id), jobId: id(run.job_id), sessionId: nullable(run.session_id), turnId: nullable(run.turn_id),
      profileRevision, createdAt: timestamp(run.created_at), roundsLimited: boolean(run.rounds_limited), rounds };
  });
  distinct(runs.map(run => run.runId));
  distinct(runs.flatMap(run => run.rounds.map(round => round.moveId)));
  return { schemaVersion: 1, profile: { presetId: owner.presetId, revision: owner.expectedRevision,
    displayName: string(profile.display_name), executionProfile: id(profile.execution_profile) },
    capture: capture(data.capture), configuredGraph: graph(data.configured_graph), historyLimit: 20, runs };
}

function request(value: unknown, owner: AgentDebuggerSelection & { moveId: string }): AgentDebuggerRequest {
  const data = exact(value, ["schema_version", "preset_id", "profile_revision", "run_id", "job_id", "session_id", "turn_id", "move_id", "ordinal",
    "prepared_at", "expires_at", "capture_state", "reason", "graph"]);
  if (data.schema_version !== 1 || data.preset_id !== owner.presetId || data.move_id !== owner.moveId) invalid();
  const profileRevision = revision(data.profile_revision);
  const captureState = state(data.capture_state), preparedAt = nullable(data.prepared_at, timestamp), expiresAt = nullable(data.expires_at, timestamp);
  if (captureState === "captured" && (!preparedAt || !expiresAt || Date.parse(expiresAt) <= Date.parse(preparedAt))) invalid();
  const requestGraph = graph(data.graph);
  if (captureState !== "captured" && requestGraph.nodes.some(node => node.contentState === "captured")) invalid();
  return { schemaVersion: 1, presetId: owner.presetId, profileRevision, runId: id(data.run_id), jobId: id(data.job_id),
    sessionId: nullable(data.session_id), turnId: nullable(data.turn_id), moveId: owner.moveId, ordinal: integer(data.ordinal, 1),
    preparedAt, expiresAt, captureState, reason: nullable(data.reason, value => string(value, 4_096, true)), graph: requestGraph };
}
