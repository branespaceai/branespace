// @vitest-environment node
import { expect, test, vi } from "vitest";
import { createRelevanceIndexOperations, parseIndex } from "./reindexClient";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
const raw = { source_plugin_id: "example.source", owner_plugin_id: "example.index",
  embedding_provider_id: "example.embed", embedding_model_id: "model", external_egress: false,
  state: "needs_reindex", needs_reindex: true, target_key: `sha256:${"a".repeat(64)}`,
  confirmation_digest: `sha256:${"b".repeat(64)}`, job_id: null,
  completed_revisions: null, total_revisions: null, can_reindex: true };

test("inspection stays read-only and starting sends only exact operator confirmation", async () => {
  const client = { get: vi.fn().mockResolvedValue({ indexes: [raw] }), post: vi.fn().mockResolvedValue(raw) };
  const ops = createRelevanceIndexOperations(client as unknown as TrustedRouteClient);
  const [index] = await ops.inspectRelevanceIndexes();
  expect(client.post).not.toHaveBeenCalled();
  await ops.startRelevanceReindex({ sourcePluginId: index!.sourcePluginId,
    confirmationDigest: index!.confirmationDigest!, confirmed: true });
  expect(client.post).toHaveBeenCalledWith("/api/v1/relevance-federations/indexes/reindex", expect.objectContaining({
    body: { source_plugin_id: "example.source", confirmation_digest: raw.confirmation_digest, confirmed: true },
  }));
});

test.each([
  { ...raw, state: "invented" }, { ...raw, can_reindex: 1 }, { ...raw, target_key: "bad" },
  { ...raw, completed_revisions: 5, total_revisions: 2 }, { ...raw, secret: "unexpected" },
])("rejects malformed or unbounded index facts", value => expect(() => parseIndex(value)).toThrow());
