import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { NativeToolFields, nativeToolBindings, type NativeToolBindings } from "./NativeToolFields";
import { chooseProfileOption, profileButton, profileControl, profileValue } from "./profileTestControls";
import type { NativeToolOption, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";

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

function unverifiedFixture() {
  const selected = vi.fn(), busy = vi.fn();
  const candidate: NativeToolOption = { capabilityName: "image.generate", providerId: "image-provider",
    providerPluginId: "image-plugin", modelId: "new-target", compatibility: "unverified", checkScopeDigest: `sha256:${"a".repeat(64)}` };
  const listNativeToolOptions = vi.fn().mockResolvedValue([candidate]);
  const checkNativeToolCompatibility = vi.fn<NonNullable<OnboardingOperations["checkNativeToolCompatibility"]>>()
    .mockImplementation(async input => ({ operationId: input.operationId, state: "supported" }));
  let external!: (value: NativeToolBindings) => void;
  dispose = render(() => {
    const [value, setValue] = createSignal(nativeToolBindings()); external = setValue;
    return <NativeToolFields operations={{ listNativeToolOptions, checkNativeToolCompatibility }} value={value()} disabled={false}
      onChange={next => { setValue(next); selected(next); }} onBusy={busy} />;
  }, document.body);
  return { candidate, selected, busy, listNativeToolOptions, checkNativeToolCompatibility, external,
    async choose() {
      profileButton(document, "Fetch image and Web tools").click();
      await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
      chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([candidate.providerId, candidate.providerPluginId, candidate.modelId]));
    } };
}

test("unverified choices require an explicit billable check before binding and preserve save blocking", async () => {
  const f = unverifiedFixture(); await f.choose();
  expect(document.body.textContent).toContain("Compatibility not checked");
  expect(document.body.textContent).toContain("one real, potentially billable request with synthetic content");
  expect(document.body.textContent).toContain("does not send your profile or conversation content");
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Check compatibility").click(); profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(f.selected).toHaveBeenCalledOnce());
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledWith(expect.objectContaining({ capabilityName: "image.generate",
    providerId: f.candidate.providerId, providerPluginId: f.candidate.providerPluginId, modelId: f.candidate.modelId,
    expectedScopeDigest: f.candidate.checkScopeDigest, allowBillableCheck: true }));
  expect(f.selected).toHaveBeenLastCalledWith(expect.objectContaining({ imageGenerationModelId: "new-target" }));
  expect(f.busy).toHaveBeenLastCalledWith(false);
});

test.each(["not_confirmed", "unavailable", "access_denied", "outcome_unknown"] as const)("%s never saves an unverified binding or repeats a check", async state => {
  const f = unverifiedFixture();
  f.checkNativeToolCompatibility.mockImplementation(async input => ({ operationId: input.operationId, state }));
  await f.choose(); profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(document.querySelector('[role="status"]')).not.toBeNull());
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
  if (state === "outcome_unknown") {
    expect(profileButton(document, "Check compatibility").disabled).toBe(true);
    profileButton(document, "Check compatibility").click();
    expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
  }
  profileButton(document, "Keep current selection").click();
  expect(f.selected).not.toHaveBeenCalled(); expect(f.busy).toHaveBeenLastCalledWith(false);
});

test.each(["dispose", "changed selection"])("late support evidence cannot bind after %s", async change => {
  const f = unverifiedFixture(); let resolve!: (result: { operationId: string; state: "supported" }) => void;
  f.checkNativeToolCompatibility.mockImplementation(() => new Promise(done => { resolve = done; }));
  await f.choose(); profileButton(document, "Check compatibility").click();
  const input = f.checkNativeToolCompatibility.mock.calls[0]![0];
  if (change === "dispose") { dispose!(); dispose = undefined; expect(input.signal?.aborted).toBe(true); }
  else f.external({ ...nativeToolBindings(), webSearchProviderId: "other", webSearchProviderPluginId: "other-plugin", webSearchModelId: "other-model" });
  resolve({ operationId: input.operationId, state: "supported" });
  await Promise.resolve(); await Promise.resolve();
  expect(f.selected).not.toHaveBeenCalled();
});

test("an unverified choice without an exact current scope cannot start a billable check", async () => {
  const f = unverifiedFixture();
  f.listNativeToolOptions.mockResolvedValue([{ ...f.candidate, checkScopeDigest: null }]);
  await f.choose();
  expect(document.body.textContent).toContain("A current provider scope is unavailable");
  expect(profileButton(document, "Check compatibility").disabled).toBe(true);
  profileButton(document, "Check compatibility").click();
  expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled(); expect(f.selected).not.toHaveBeenCalled();
});

test("a lost billable-check receipt stays unknown and is not resubmitted by reselecting the same scoped model", async () => {
  const f = unverifiedFixture();
  f.checkNativeToolCompatibility.mockRejectedValue(new Error("lost response"));
  await f.choose(); profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("The check's outcome is unknown"));
  expect(profileButton(document, "Check compatibility").disabled).toBe(true);
  profileButton(document, "Keep current selection").click();
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(profileButton(document, "Check compatibility").disabled).toBe(true);
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce(); expect(f.selected).not.toHaveBeenCalled();
});

test("fetching a saved unverified binding offers its exact check without changing or reselecting the tool", async () => {
  const f = unverifiedFixture();
  const saved = { ...nativeToolBindings(), imageGenerationProviderId: f.candidate.providerId,
    imageGenerationProviderPluginId: f.candidate.providerPluginId, imageGenerationModelId: f.candidate.modelId };
  f.external(saved);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(f.busy).toHaveBeenLastCalledWith(true);
  expect(profileButton(document, "Check compatibility").disabled).toBe(false);
  expect(profileButton(document, "Turn this tool off").disabled).toBe(false);
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(f.selected).toHaveBeenCalledOnce());
  expect(f.selected).toHaveBeenLastCalledWith(saved);
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce(); expect(f.busy).toHaveBeenLastCalledWith(false);
});

test("a saved unverified tool can explicitly be turned off without running a check", async () => {
  const f = unverifiedFixture();
  f.external({ ...nativeToolBindings(), imageGenerationProviderId: f.candidate.providerId,
    imageGenerationProviderPluginId: f.candidate.providerPluginId, imageGenerationModelId: f.candidate.modelId });
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Turn this tool off").click();
  expect(f.selected).toHaveBeenLastCalledWith(nativeToolBindings());
  expect(f.busy).toHaveBeenLastCalledWith(false); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
});

test("recovery requires an explicit current fetch without reporting idle review as working", async () => {
  const busy = vi.fn(), working = vi.fn(), selected = vi.fn();
  const candidate: NativeToolOption = { capabilityName: "image.generate", providerId: "saved-provider", providerPluginId: "saved-plugin", modelId: "saved-model", compatibility: "supported" };
  const listNativeToolOptions = vi.fn().mockResolvedValue([candidate]);
  dispose = render(() => {
    const [value, setValue] = createSignal<NativeToolBindings>({ ...nativeToolBindings(), imageGenerationProviderId: candidate.providerId,
      imageGenerationProviderPluginId: candidate.providerPluginId, imageGenerationModelId: candidate.modelId });
    return <NativeToolFields operations={{ listNativeToolOptions }} value={value()} disabled={false} requireCurrentOptions
      onBusy={busy} onWorking={working} onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  expect(listNativeToolOptions).not.toHaveBeenCalled();
  expect(busy).toHaveBeenLastCalledWith(true); expect(working).toHaveBeenLastCalledWith(false);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(busy).toHaveBeenLastCalledWith(false));
  expect(selected).not.toHaveBeenCalled();
  listNativeToolOptions.mockRejectedValueOnce(new Error("discovery unavailable"));
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Tool choices could not be fetched"));
  expect(busy).toHaveBeenLastCalledWith(true); expect(working).toHaveBeenLastCalledWith(false);
  expect(selected).not.toHaveBeenCalled();
  chooseProfileOption(profileControl(document, "Image generation"), "");
  expect(busy).toHaveBeenLastCalledWith(false);
});

test("a saved recovery target absent from current choices stays selected and unconfirmed until changed", async () => {
  const busy = vi.fn(), selected = vi.fn();
  const listNativeToolOptions = vi.fn().mockResolvedValue([]);
  dispose = render(() => {
    const [value, setValue] = createSignal<NativeToolBindings>({ ...nativeToolBindings(), imageGenerationProviderId: "saved-provider",
      imageGenerationProviderPluginId: "saved-plugin", imageGenerationModelId: "saved-model" });
    return <NativeToolFields operations={{ listNativeToolOptions }} value={value()} disabled={false} requireCurrentOptions
      onBusy={busy} onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(document.body.textContent).toContain("The saved selection is not in the current choices. Compatibility cannot be confirmed.");
  expect(selected).not.toHaveBeenCalled(); expect(busy).toHaveBeenLastCalledWith(true);
  chooseProfileOption(profileControl(document, "Image generation"), "");
  expect(busy).toHaveBeenLastCalledWith(false);
});

test("a late recovery fetch cannot confirm support after its operations are replaced", async () => {
  const busy = vi.fn();
  const candidate: NativeToolOption = { capabilityName: "image.generate", providerId: "saved-provider", providerPluginId: "saved-plugin", modelId: "saved-model", compatibility: "supported" };
  let resolve!: (value: NativeToolOption[]) => void;
  const oldOperations = { listNativeToolOptions: vi.fn(() => new Promise<NativeToolOption[]>(done => { resolve = done; })) };
  const newOperations = { listNativeToolOptions: vi.fn().mockResolvedValue([candidate]) };
  const [operations, setOperations] = createSignal<Pick<OnboardingOperations, "listNativeToolOptions">>(oldOperations);
  dispose = render(() => <NativeToolFields operations={operations()} value={{ ...nativeToolBindings(),
    imageGenerationProviderId: candidate.providerId, imageGenerationProviderPluginId: candidate.providerPluginId,
    imageGenerationModelId: candidate.modelId }} disabled={false} requireCurrentOptions onBusy={busy} onChange={vi.fn()} />, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  setOperations(newOperations);
  resolve([candidate]);
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(busy).toHaveBeenLastCalledWith(true);
  expect(newOperations.listNativeToolOptions).not.toHaveBeenCalled();
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(busy).toHaveBeenLastCalledWith(false));
});
