import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { NativeToolFields, nativeToolBindings, type NativeToolBindings } from "./NativeToolFields";
import { chooseProfileOption, profileButton, profileControl, profileValue } from "./profileTestControls";
import type { NativeToolOption } from "../../../../contracts/onboarding/onboarding";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); vi.restoreAllMocks(); });

test("fetching ready tools does not enable them; explicit selection keeps independent provider/model identities", async () => {
  const selected = vi.fn();
  const options: NativeToolOption[] = [
    { capabilityName: "image.generate", providerId: "image-provider", providerPluginId: "image-plugin", modelId: "image-target" },
    { capabilityName: "web.search", providerId: "search-provider", providerPluginId: "search-plugin", modelId: "search-target" },
  ];
  const listNativeToolOptions = vi.fn().mockResolvedValue(options);
  dispose = render(() => {
    const [value, setValue] = createSignal(nativeToolBindings());
    return <NativeToolFields operations={{ listNativeToolOptions }} value={value()} disabled={false}
      onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(selected).not.toHaveBeenCalled();
  expect(profileValue(profileControl(document, "Image generation"))).toBe("");
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify(["image-provider", "image-plugin", "image-target"]));
  chooseProfileOption(profileControl(document, "Web search"), JSON.stringify(["search-provider", "search-plugin", "search-target"]));
  expect(selected).toHaveBeenLastCalledWith({
    imageGenerationProviderId: "image-provider", imageGenerationProviderPluginId: "image-plugin", imageGenerationModelId: "image-target",
    webSearchProviderId: "search-provider", webSearchProviderPluginId: "search-plugin", webSearchModelId: "search-target",
  });
  chooseProfileOption(profileControl(document, "Web search"), "");
  expect(selected).toHaveBeenLastCalledWith(expect.objectContaining({
    imageGenerationModelId: "image-target", webSearchProviderId: null, webSearchProviderPluginId: null, webSearchModelId: null,
  }));
});

test("an unavailable catalog retains the saved selection and late responses cannot update a closed editor", async () => {
  const selected = vi.fn();
  const value = { ...nativeToolBindings(), imageGenerationProviderId: "saved-provider", imageGenerationProviderPluginId: "saved-plugin", imageGenerationModelId: "saved-model" };
  const listNativeToolOptions = vi.fn().mockRejectedValue(new Error("fixture unavailable"));
  dispose = render(() => <NativeToolFields operations={{ listNativeToolOptions }} value={value} disabled={false} onChange={selected} />, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Your selected image and Web providers have been kept"));
  expect(profileValue(profileControl(document, "Image generation"))).toBe(JSON.stringify(["saved-provider", "saved-plugin", "saved-model"]));
  let resolve!: (options: readonly NativeToolOption[]) => void;
  listNativeToolOptions.mockImplementation(() => new Promise(done => { resolve = done; }));
  profileButton(document, "Fetch image and Web tools").click();
  const signal = listNativeToolOptions.mock.calls.at(-1)![0].signal as AbortSignal;
  dispose(); dispose = undefined;
  expect(signal.aborted).toBe(true);
  resolve([]);
  await Promise.resolve();
  expect(selected).not.toHaveBeenCalled();
});

test("a current provider owned by a different plugin stays distinct from the saved binding", async () => {
  const selected = vi.fn();
  const listNativeToolOptions = vi.fn().mockResolvedValue([
    { capabilityName: "image.generate", providerId: "shared-provider", providerPluginId: "current-plugin", modelId: "shared-model" },
  ]);
  dispose = render(() => {
    const [value, setValue] = createSignal<NativeToolBindings>({
      ...nativeToolBindings(), imageGenerationProviderId: "shared-provider",
      imageGenerationProviderPluginId: "saved-plugin", imageGenerationModelId: "shared-model",
    });
    return <NativeToolFields operations={{ listNativeToolOptions }} value={value()} disabled={false}
      onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  const control = profileControl(document, "Image generation");
  expect(control.textContent).toContain("saved selection");
  expect(selected).not.toHaveBeenCalled();
  chooseProfileOption(control, JSON.stringify(["shared-provider", "current-plugin", "shared-model"]));
  expect(selected).toHaveBeenLastCalledWith(expect.objectContaining({
    imageGenerationProviderId: "shared-provider", imageGenerationProviderPluginId: "current-plugin",
    imageGenerationModelId: "shared-model",
  }));
});
