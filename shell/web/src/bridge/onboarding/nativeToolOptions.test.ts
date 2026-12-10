// @vitest-environment node
import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createOnboardingOperations } from "./onboardingClient";

const image = {
  capability_name: "image.generate",
  provider_id: "fixture.image",
  provider_plugin_id: "fixture.provider",
  model_id: "exact-image-target",
};

const catalogDigest = `sha256:${"c".repeat(64)}`;
const cursor = `${catalogDigest}:256`;

function client(value: unknown) {
  if (value && typeof value === "object" && "options" in value) {
    value = { catalog_digest: catalogDigest, next_cursor: null, ...value };
  }
  return {
    get: vi.fn().mockResolvedValue(value),
    post: vi.fn().mockResolvedValue(value), put: vi.fn(), delete: vi.fn(),
    postBinary: vi.fn(), postWithoutBody: vi.fn(),
  } satisfies TrustedRouteClient;
}

describe("reviewed function-model checks", () => {
  const target = { providerId: "model.primary", providerPluginId: "fixture.provider", modelId: "exact/model",
    contractId: "model.infer.contextual_tools.v2" as const };
  const coordinates = { provider_id: target.providerId, provider_plugin_id: target.providerPluginId,
    model_id: target.modelId, contract_id: target.contractId };
  const response = { ...coordinates, capability_name: "model.infer", connection_id: "my-route", scope_digest: catalogDigest };
  const consent = { ...target, operationId: "fcd9187c-6830-48ce-a177-112233445566", expectedScopeDigest: catalogDigest, allowBillableCheck: true as const };

  test("reviews the exact route locally and rejects a substituted model or contract", async () => {
    const transport = client(response);
    const ops = createOnboardingOperations(transport);
    await expect(ops.reviewFunctionModel!(target)).resolves.toMatchObject({ ...target, connectionId: "my-route", scopeDigest: catalogDigest });
    expect(transport.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/function-models/review", expect.objectContaining({ body: coordinates }));
    for (const mismatch of [{ model_id: "another" }, { contract_id: "model.infer.tools.v1" }, { scope_digest: "missing" }]) {
      transport.post.mockResolvedValueOnce({ ...response, ...mismatch });
      await expect(ops.reviewFunctionModel!(target)).rejects.toThrow();
    }
    await expect(ops.reviewFunctionModel!({ ...target, modelId: "*" })).rejects.toThrow();
    expect(transport.post).toHaveBeenCalledTimes(4);
  });
  test("requires explicit consent and verifies the one-shot check receipt", async () => {
    const transport = client({ schema_version: 1, operation_id: consent.operationId, state: "supported" });
    const ops = createOnboardingOperations(transport);
    await expect(ops.checkFunctionModel!({ ...consent, allowBillableCheck: false as never })).rejects.toThrow();
    await expect(ops.checkFunctionModel!({ ...consent, expectedScopeDigest: "changed" })).rejects.toThrow();
    expect(transport.post).not.toHaveBeenCalled();
    await expect(ops.checkFunctionModel!(consent)).resolves.toEqual({ operationId: consent.operationId, state: "supported" });
    expect(transport.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/function-models/check", expect.objectContaining({
      body: { ...coordinates, operation_id: consent.operationId, expected_scope_digest: catalogDigest, allow_billable_check: true },
    }));
    transport.post.mockResolvedValueOnce({ schema_version: 1, operation_id: "different", state: "supported" });
    await expect(ops.checkFunctionModel!(consent)).rejects.toThrow();
    expect(transport.post).toHaveBeenCalledTimes(2);
  });
});

describe("native image and web role options", () => {
  test("queries only the saved native model and rejects substitutions", async () => {
    const selections = [{ capabilityName: "image.generate" as const, providerId: image.provider_id,
      providerPluginId: image.provider_plugin_id, modelId: image.model_id }];
    const transport = client({ schema_version: 1, options: [image] });
    const reader = createOnboardingOperations(transport).listNativeToolOptions!;
    await reader({ selections });
    expect(transport.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/native-tool-options/query",
      expect.objectContaining({ body: { selections: [image] } }));
    await expect(reader({ selections: [...selections, ...selections] })).rejects.toThrow();
    expect(transport.post).toHaveBeenCalledOnce();
    const wrong = client({ schema_version: 1, options: [{ ...image, provider_plugin_id: "different" }] });
    await expect(createOnboardingOperations(wrong).listNativeToolOptions!({ selections })).rejects.toThrow();
  });
  test("reads exact provider targets without saving a selection or granting access", async () => {
    const transport = client({ schema_version: 1, options: [image, {
      ...image, capability_name: "web.search", provider_id: "independent.search", model_id: "search-v1",
    }] });
    const signal = new AbortController().signal;
    const options = await createOnboardingOperations(transport).listNativeToolOptions!({ signal });
    expect(options.options).toEqual([
      { capabilityName: "image.generate", providerId: "fixture.image", providerPluginId: "fixture.provider", modelId: "exact-image-target", compatibility: "supported", checkScopeDigest: null },
      { capabilityName: "web.search", providerId: "independent.search", providerPluginId: "fixture.provider", modelId: "search-v1", compatibility: "supported", checkScopeDigest: null },
    ]);
    expect(transport.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/native-tool-options/query", {
      headers: { Accept: "application/json; profile=tool-model-evidence" }, body: {}, signal, maxResponseBytes: 1_048_576,
    });
    expect(transport.get).not.toHaveBeenCalled();
    expect(transport.put).not.toHaveBeenCalled();
    expect(transport.delete).not.toHaveBeenCalled();
  });

  test.each([
    { schema_version: 2, options: [] },
    { schema_version: 1, options: [{ ...image, evidence: "suggested", compatibility: "supported" }] },
    { schema_version: 1, options: [{ ...image, evidence: "checked", compatibility: "unverified" }] },
    { schema_version: 1, options: [{ ...image, evidence: "guessed" }] },
    { schema_version: 1, options: [image, image] },
    { schema_version: 1, options: [image], secret: "private" },
    { schema_version: 1, options: [{ ...image, capability_name: "model.infer" }] },
    { schema_version: 1, options: [{ ...image, model_id: " padded " }] },
    { schema_version: 1, options: [{ ...image, model_id: "x".repeat(256) }] },
    { schema_version: 1, options: [{ ...image, model_id: "é".repeat(128) }] },
    { schema_version: 1, options: [{ ...image, model_id: "bad\0model" }] },
    { schema_version: 1, options: [{ ...image, model_id: "\uD800" }] },
    { schema_version: 1, options: [{ ...image, availability: "available" }] },
    { schema_version: 1, options: [{ ...image, compatibility: "available" }] },
    { schema_version: 1, options: [{ ...image, compatibility: null }] },
    { schema_version: 1, options: [{ ...image, check_scope_digest: "invalid" }] },
    { schema_version: 1, options: [{ ...image, compatibility: "supported" }, { ...image, compatibility: "unverified" }] },
    { schema_version: 1, options: Array.from({ length: 257 }, (_, i) => ({ ...image, model_id: `model-${i}` })) },
  ])("rejects malformed or ambiguous options without defaulting", async (response) => {
    await expect(createOnboardingOperations(client(response)).listNativeToolOptions!()).rejects.toThrow();
  });

  test("empty current options stay empty", async () => {
    await expect(createOnboardingOperations(client({ schema_version: 1, options: [] })).listNativeToolOptions!())
      .resolves.toEqual({ options: [], catalogDigest, nextCursor: null });
  });

  test("keeps unverified models visible and permits 256 options per tool", async () => {
    const values = ["image.generate", "web.search"].flatMap(capability_name => Array.from({ length: 256 }, (_, index) =>
      ({ ...image, capability_name, model_id: `model-${index}`, compatibility: "unverified" })));
    const result = await createOnboardingOperations(client({ schema_version: 1, options: values })).listNativeToolOptions!();
    expect(result.options).toHaveLength(512);
    expect(result.options.every(item => item.compatibility === "unverified")).toBe(true);
  });

  const operationId = "77777777-7777-4777-8777-777777777777";
  const check = { operationId, expectedScopeDigest: `sha256:${"a".repeat(64)}`, capabilityName: "image.generate" as const, providerId: image.provider_id,
    providerPluginId: image.provider_plugin_id, modelId: image.model_id, allowBillableCheck: true as const };
  test.each(["supported", "not_confirmed", "outcome_unknown", "unavailable", "access_denied"])("checks only the explicitly consented target and validates %s", async state => {
    const transport = client({ schema_version: 1, operation_id: operationId, state });
    const result = await createOnboardingOperations(transport).checkNativeToolCompatibility!(check);
    expect(result).toEqual({ operationId, state });
    expect(transport.post).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/native-tool-options/check", {
      body: { operation_id: operationId, expected_scope_digest: check.expectedScopeDigest, capability_name: "image.generate", provider_id: image.provider_id,
        provider_plugin_id: image.provider_plugin_id, model_id: image.model_id, allow_billable_check: true },
      signal: undefined, maxResponseBytes: 65_536,
    });
  });
  test.each([
    { schema_version: 1, operation_id: "88888888-8888-4888-8888-888888888888", state: "supported" },
    { schema_version: 2, operation_id: operationId, state: "supported" },
    { schema_version: 1, operation_id: operationId, state: "ready" },
    { schema_version: 1, operation_id: operationId, state: "supported", extra: "untrusted" },
  ])("rejects uncorrelated compatibility evidence without repeating a check", async response => {
    const transport = client(response);
    await expect(createOnboardingOperations(transport).checkNativeToolCompatibility!(check)).rejects.toThrow();
    expect(transport.post).toHaveBeenCalledOnce();
  });
  test("refuses missing explicit billable consent before transport", async () => {
    const transport = client({});
    await expect(createOnboardingOperations(transport).checkNativeToolCompatibility!({ ...check, allowBillableCheck: false as never })).rejects.toThrow();
    expect(transport.post).not.toHaveBeenCalled();
  });
  test("refuses missing captured scope before transport", async () => {
    const transport = client({});
    await expect(createOnboardingOperations(transport).checkNativeToolCompatibility!({ ...check, expectedScopeDigest: undefined as never })).rejects.toThrow();
    expect(transport.post).not.toHaveBeenCalled();
  });
});

describe("native tool catalogue pages", () => {
  const fullPage = Array.from({ length: 256 }, (_, i) => ({ ...image, model_id: `model-${i}` }));
  test("returns a bounded first page and sends only the explicitly requested continuation", async () => {
    const transport = client({ schema_version: 1, options: fullPage, next_cursor: cursor });
    const operations = createOnboardingOperations(transport);
    const first = await operations.listNativeToolOptions!();
    expect(first.options).toHaveLength(256);
    expect(first.nextCursor).toBe(cursor);
    expect(transport.post).toHaveBeenCalledOnce();
    transport.post.mockResolvedValue({ schema_version: 1, options: [image], catalog_digest: catalogDigest, next_cursor: null });
    const second = await operations.listNativeToolOptions!({ cursor: first.nextCursor });
    expect(second.options).toHaveLength(1);
    expect(second.nextCursor).toBeNull();
    expect(transport.post).toHaveBeenLastCalledWith("/api/v1/onboarding/native-tool-options/query", {
      headers: { Accept: "application/json; profile=tool-model-evidence" }, body: { cursor }, signal: undefined, maxResponseBytes: 1_048_576,
    });
  });
  test.each(["invalid", `${catalogDigest}:0`, `${catalogDigest}:1`, `${catalogDigest}:0256`, `${catalogDigest}:2147483648`])(
    "rejects invalid input cursor %s before transport", async invalid => {
      const transport = client({});
      await expect(createOnboardingOperations(transport).listNativeToolOptions!({ cursor: invalid })).rejects.toThrow();
      expect(transport.post).not.toHaveBeenCalled();
    },
  );
  test.each([
    { catalog_digest: "invalid", next_cursor: null },
    { catalog_digest: `sha256:${"d".repeat(64)}`, next_cursor: null },
    { catalog_digest: catalogDigest, next_cursor: cursor },
    { catalog_digest: catalogDigest, next_cursor: `${catalogDigest}:768` },
    { catalog_digest: catalogDigest, next_cursor: `sha256:${"d".repeat(64)}:512` },
  ])("rejects changed, repeating or skipped continuation metadata", async metadata => {
    const transport = client({ schema_version: 1, options: fullPage, ...metadata });
    await expect(createOnboardingOperations(transport).listNativeToolOptions!({ cursor })).rejects.toThrow();
    expect(transport.post).toHaveBeenCalledOnce();
  });
  test("rejects an empty continuation and an incomplete page claiming more results", async () => {
    await expect(createOnboardingOperations(client({ schema_version: 1, options: [] })).listNativeToolOptions!({ cursor })).rejects.toThrow();
    await expect(createOnboardingOperations(client({ schema_version: 1, options: [image], next_cursor: cursor })).listNativeToolOptions!()).rejects.toThrow();
  });
});
