import type { NativeToolSelection, SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";

export type NativeToolBindings = Pick<SequentialCompositionPreset,
  "imageGenerationProviderId" | "imageGenerationProviderPluginId" | "imageGenerationModelId" |
  "webSearchProviderId" | "webSearchProviderPluginId" | "webSearchModelId">;

export const nativeRoles = [
  { capability: "image.generate", label: "Image generation", title: "Generate images", icon: "spark", provider: "imageGenerationProviderId", plugin: "imageGenerationProviderPluginId", model: "imageGenerationModelId" },
  { capability: "web.search", label: "Web search", title: "Search the web", icon: "globe", provider: "webSearchProviderId", plugin: "webSearchProviderPluginId", model: "webSearchModelId" },
] as const;

export function nativeToolBindings(value?: NativeToolBindings): NativeToolBindings {
  return {
    imageGenerationProviderId: value?.imageGenerationProviderId ?? null,
    imageGenerationProviderPluginId: value?.imageGenerationProviderPluginId ?? null,
    imageGenerationModelId: value?.imageGenerationModelId ?? null,
    webSearchProviderId: value?.webSearchProviderId ?? null,
    webSearchProviderPluginId: value?.webSearchProviderPluginId ?? null,
    webSearchModelId: value?.webSearchModelId ?? null,
  };
}

export function savedNativeSelections(value: NativeToolBindings): NativeToolSelection[] {
  return nativeRoles.flatMap(role => {
    const providerId = value[role.provider], providerPluginId = value[role.plugin], modelId = value[role.model];
    return providerId && providerPluginId && modelId ? [{ capabilityName: role.capability, providerId, providerPluginId, modelId }] : [];
  });
}

export function nativeCheckDisclosure(capability: NativeToolSelection["capabilityName"]) {
  return capability === "image.generate"
    ? "The provider will receive a request to generate a small blue circle on a white background. Charges may apply."
    : "The provider will receive a web search for the official World Wide Web Consortium website. Charges may apply.";
}
