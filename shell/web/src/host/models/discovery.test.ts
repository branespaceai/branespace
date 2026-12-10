// @vitest-environment node
import { expect, test, vi } from "vitest";
import type { ModelOptionCatalog, ModelProviderAccountCatalog } from "../../contracts/agents/agentic";
import { discoverInferenceModels } from "./discovery";

function fixture() {
  const catalog: ModelOptionCatalog = {
    state: "ready", reason: null, requestedProviderId: "example.provider", providerId: "example.provider",
    providerPluginId: "example.plugin", capabilityName: "model.infer", providerClass: "cloud_api",
    dataEgressClass: "external", connectionTypeId: "example.connection", providerArtifactDigest: "digest",
    options: [{ modelId: "suggested.model", availability: "available" }],
  };
  const { options: _options, ...identity } = catalog;
  const account: ModelProviderAccountCatalog = { ...identity, models: [
    { modelId: "account.model", classification: "account_available", ownedBy: null, createdAt: null },
  ] };
  const operations = { listModelOptions: vi.fn().mockResolvedValue(catalog), listProviderAccountModels: vi.fn().mockResolvedValue(account) };
  const controller = new AbortController();
  return { catalog, account, operations, controller,
    discover: () => discoverInferenceModels(operations, "example.provider", controller.signal) };
}

test("cloud account discovery uses the exact provider and cancellation scope", async () => {
  const f = fixture();
  const result = await f.discover();
  expect(result.options).toEqual([{ modelId: "account.model", availability: "account_available" }]);
  expect(result.warning).toBeUndefined();
  expect(f.operations.listModelOptions).toHaveBeenCalledExactlyOnceWith("example.provider", { signal: f.controller.signal });
  expect(f.operations.listProviderAccountModels).toHaveBeenCalledExactlyOnceWith("example.provider", { signal: f.controller.signal });
});

test("local discovery uses the provider's own options without account discovery", async () => {
  const f = fixture(); f.operations.listModelOptions.mockResolvedValue({ ...f.catalog, providerClass: "local" });
  expect((await f.discover()).options).toEqual(f.catalog.options);
  expect(f.operations.listProviderAccountModels).not.toHaveBeenCalled();
});

test("an empty account catalog remains empty instead of silently substituting suggestions", async () => {
  const f = fixture(); f.operations.listProviderAccountModels.mockResolvedValue({ ...f.account, models: [] });
  const result = await f.discover(); expect(result.options).toEqual([]); expect(result.warning).toBeUndefined();
});

test.each(["throw", "unavailable"])("%s account discovery returns labeled suggestions without raw errors", async mode => {
  const f = fixture();
  if (mode === "throw") f.operations.listProviderAccountModels.mockRejectedValue(new Error("private failure"));
  else f.operations.listProviderAccountModels.mockResolvedValue({ ...f.account, state: "unavailable", reason: "private failure" });
  const result = await f.discover(); expect(result.options).toEqual(f.catalog.options);
  expect(result.warning).toContain("Account models could not be fetched. Showing provider suggestions");
  expect(result.warning).not.toContain("private failure");
});

test.each(["requestedProviderId", "providerId", "providerPluginId", "capabilityName"])("ignores account candidates for a mismatched %s", async field => {
  const f = fixture(); f.operations.listProviderAccountModels.mockResolvedValue({ ...f.account, [field]: "wrong" });
  const result = await f.discover(); expect(result.options).toEqual(f.catalog.options); expect(result.warning).toBeDefined();
});

test.each(["state", "requestedProviderId", "providerId", "capabilityName"])("rejects invalid suggestion %s before account discovery", async field => {
  const f = fixture(); f.operations.listModelOptions.mockResolvedValue({ ...f.catalog, [field]: "wrong" });
  await expect(f.discover()).rejects.toThrow("Inference model discovery is unavailable");
  expect(f.operations.listProviderAccountModels).not.toHaveBeenCalled();
});

test.each(["suggestions", "account"])("cancellation during %s does not fall back or issue another request", async phase => {
  const f = fixture();
  if (phase === "suggestions") f.operations.listModelOptions.mockImplementation(async () => { f.controller.abort(); return f.catalog; });
  else f.operations.listProviderAccountModels.mockImplementation(async () => { f.controller.abort(); throw new Error("cancelled"); });
  await expect(f.discover()).rejects.toThrow();
  expect(f.operations.listProviderAccountModels).toHaveBeenCalledTimes(phase === "suggestions" ? 0 : 1);
});
