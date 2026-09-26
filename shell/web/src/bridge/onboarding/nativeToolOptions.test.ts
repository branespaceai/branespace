import { describe, expect, test, vi } from "vitest";

import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { createOnboardingOperations } from "./onboardingClient";

const image = {
  capability_name: "image.generate",
  provider_id: "fixture.image",
  provider_plugin_id: "fixture.provider",
  model_id: "exact-image-target",
};

function client(value: unknown) {
  return {
    get: vi.fn().mockResolvedValue(value),
    post: vi.fn(), put: vi.fn(), delete: vi.fn(),
    postBinary: vi.fn(), postWithoutBody: vi.fn(),
  } satisfies TrustedRouteClient;
}

describe("native image and web role options", () => {
  test("reads exact provider targets without saving a selection or granting access", async () => {
    const transport = client({ schema_version: 1, options: [image, {
      ...image, capability_name: "web.search", provider_id: "independent.search", model_id: "search-v1",
    }] });
    const signal = new AbortController().signal;
    const options = await createOnboardingOperations(transport).listNativeToolOptions!({ signal });
    expect(options).toEqual([
      { capabilityName: "image.generate", providerId: "fixture.image", providerPluginId: "fixture.provider", modelId: "exact-image-target" },
      { capabilityName: "web.search", providerId: "independent.search", providerPluginId: "fixture.provider", modelId: "search-v1" },
    ]);
    expect(transport.get).toHaveBeenCalledExactlyOnceWith("/api/v1/onboarding/native-tool-options", {
      signal, maxResponseBytes: 262_144,
    });
    expect(transport.post).not.toHaveBeenCalled();
    expect(transport.put).not.toHaveBeenCalled();
    expect(transport.delete).not.toHaveBeenCalled();
  });

  test.each([
    { schema_version: 2, options: [] },
    { schema_version: 1, options: [image, image] },
    { schema_version: 1, options: [image], secret: "private" },
    { schema_version: 1, options: [{ ...image, capability_name: "model.infer" }] },
    { schema_version: 1, options: [{ ...image, model_id: " padded " }] },
    { schema_version: 1, options: [{ ...image, model_id: "x".repeat(256) }] },
    { schema_version: 1, options: [{ ...image, model_id: "é".repeat(128) }] },
    { schema_version: 1, options: [{ ...image, model_id: "bad\0model" }] },
    { schema_version: 1, options: [{ ...image, model_id: "\uD800" }] },
    { schema_version: 1, options: [{ ...image, availability: "available" }] },
    { schema_version: 1, options: Array.from({ length: 257 }, (_, i) => ({ ...image, model_id: `model-${i}` })) },
  ])("rejects malformed or ambiguous options without defaulting", async (response) => {
    await expect(createOnboardingOperations(client(response)).listNativeToolOptions!()).rejects.toThrow();
  });

  test("empty current options stay empty", async () => {
    await expect(createOnboardingOperations(client({ schema_version: 1, options: [] })).listNativeToolOptions!())
      .resolves.toEqual([]);
  });
});
