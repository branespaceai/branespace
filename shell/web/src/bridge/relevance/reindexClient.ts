import type { IndexState, RelevanceIndex, RelevanceIndexOperations } from "../../contracts/relevance/reindex";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const ROOT = "/api/v1/relevance-federations/indexes";
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const ID = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const STATES = new Set<IndexState>(["unavailable", "permission_needed", "needs_reindex", "not_indexed",
  "ready", "preparing", "indexing", "finalizing", "settling", "outcome_unknown"]);
const FIELDS = ["source_plugin_id", "owner_plugin_id", "embedding_provider_id", "embedding_model_id",
  "external_egress", "state", "needs_reindex", "target_key", "confirmation_digest", "job_id",
  "completed_revisions", "total_revisions", "can_reindex"];

export function createRelevanceIndexOperations(client: TrustedRouteClient): RelevanceIndexOperations {
  return Object.freeze({
    async inspectRelevanceIndexes(options = {}) {
      const value = record(await client.get(ROOT, { ...options, maxResponseBytes: 262_144 }));
      if (Object.keys(value).length !== 1 || !Array.isArray(value.indexes) || value.indexes.length > 256)
        throw new TypeError("Invalid index status.");
      return value.indexes.map(parseIndex);
    },
    async startRelevanceReindex(request: Parameters<RelevanceIndexOperations["startRelevanceReindex"]>[0]) {
      if (!ID.test(request.sourcePluginId) || !DIGEST.test(request.confirmationDigest) || request.confirmed !== true)
        throw new TypeError("Review the selected index before rebuilding.");
      return parseIndex(await client.post(`${ROOT}/reindex`, {
        signal: request.signal, maxResponseBytes: 16_384,
        body: { source_plugin_id: request.sourcePluginId, confirmation_digest: request.confirmationDigest, confirmed: true },
      }));
    },
  });
}

export function parseIndex(input: unknown): RelevanceIndex {
  const value = record(input);
  if (Object.keys(value).length !== FIELDS.length || FIELDS.some(key => !(key in value)) ||
      typeof value.source_plugin_id !== "string" || !ID.test(value.source_plugin_id) ||
      !STATES.has(value.state as IndexState) ||
      ["external_egress", "needs_reindex", "can_reindex"].some(key => typeof value[key] !== "boolean"))
    throw new TypeError("Invalid index status.");
  const text = (key: string, pattern?: RegExp): string | null => {
    const item = value[key];
    if (item === null) return null;
    if (typeof item !== "string" || !item.length || item.length > 255 || (pattern && !pattern.test(item)))
      throw new TypeError("Invalid index identity.");
    return item;
  };
  const count = (key: string): number | null => {
    const item = value[key];
    if (item === null) return null;
    if (typeof item !== "number" || !Number.isSafeInteger(item) || item < 0)
      throw new TypeError("Invalid index progress.");
    return item;
  };
  const completed = count("completed_revisions"), total = count("total_revisions");
  if (completed !== null && total !== null && completed > total) throw new TypeError("Invalid index progress.");
  return { sourcePluginId: value.source_plugin_id, ownerPluginId: text("owner_plugin_id", ID),
    embeddingProviderId: text("embedding_provider_id", ID), embeddingModelId: text("embedding_model_id"),
    externalEgress: value.external_egress as boolean, state: value.state as IndexState,
    needsReindex: value.needs_reindex as boolean, targetKey: text("target_key", DIGEST),
    confirmationDigest: text("confirmation_digest", DIGEST), jobId: text("job_id"),
    completedRevisions: completed, totalRevisions: total, canReindex: value.can_reindex as boolean };
}
function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Invalid index response.");
  return value as Record<string, unknown>;
}
