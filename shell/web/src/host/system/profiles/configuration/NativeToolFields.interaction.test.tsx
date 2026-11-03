import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { NativeToolFields, nativeToolBindings, type NativeToolBindings } from "./NativeToolFields";
import { chooseProfileOption, profileButton, profileControl, profileOptions, profileValue } from "./profileTestControls";
import type { NativeToolOption, NativeToolOptionsPage, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); vi.restoreAllMocks(); });

test.each([
  { label: "Image generation", capability: "image.generate", provider: "imageGenerationProviderId", plugin: "imageGenerationProviderPluginId", model: "imageGenerationModelId" },
  { label: "Web search", capability: "web.search", provider: "webSearchProviderId", plugin: "webSearchProviderPluginId", model: "webSearchModelId" },
] as const)("$label filters by provider or model without changing a binding until selection", async role => {
  const selected = vi.fn(), checkNativeToolCompatibility = vi.fn();
  const options: NativeToolOption[] = [
    { capabilityName: role.capability, providerId: "openai.default", providerPluginId: "provider.openai", modelId: "studio-pro", compatibility: "supported" },
    { capabilityName: role.capability, providerId: "openai.secondary", providerPluginId: "provider.openai", modelId: "studio-mini", compatibility: "unverified" },
    { capabilityName: role.capability, providerId: "ollama.default", providerPluginId: "provider.ollama", modelId: "local-model", compatibility: "supported" },
  ];
  const saved = { ...nativeToolBindings(), [role.provider]: options[0]!.providerId,
    [role.plugin]: options[0]!.providerPluginId, [role.model]: options[0]!.modelId };
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options, catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  dispose = render(() => {
    const [value, setValue] = createSignal(saved);
    return <NativeToolFields operations={{ listNativeToolOptions, checkNativeToolCompatibility }} value={value()} disabled={false}
      onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  const input = profileControl(document, role.label) as HTMLInputElement;
  expect(input.tagName).toBe("INPUT");
  expect(input.getAttribute("aria-required")).not.toBe("true");
  const search = async (query: string) => {
    input.focus(); input.value = query; input.dispatchEvent(new Event("input", { bubbles: true }));
    await Promise.resolve();
    return profileOptions(input).map(option => option.dataset.value);
  };
  const identity = (option: NativeToolOption) => JSON.stringify([option.providerId, option.providerPluginId, option.modelId]);
  expect(await search("OPENAI")).toEqual(options.slice(0, 2).map(identity));
  expect(await search("MINI")).toEqual([identity(options[1]!)]);
  expect(selected).not.toHaveBeenCalled();
  expect(checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(await search("no-such-model")).toEqual([]);
  expect(document.body.textContent).toContain("No matching models");
  expect(profileValue(input)).toBe(identity(options[0]!));
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  expect(input.getAttribute("aria-expanded")).toBe("false");
  expect(profileValue(input)).toBe(identity(options[0]!));
  expect(selected).not.toHaveBeenCalled();
  expect(await search("")).toContain("");
  expect(selected).not.toHaveBeenCalled();
  expect(await search("LOCAL")).toEqual([identity(options[2]!)]);
  chooseProfileOption(input, identity(options[2]!));
  expect(selected).toHaveBeenLastCalledWith({ ...saved, [role.provider]: options[2]!.providerId,
    [role.plugin]: options[2]!.providerPluginId, [role.model]: options[2]!.modelId });
  chooseProfileOption(input, "");
  input.blur();
  expect(selected).toHaveBeenLastCalledWith(nativeToolBindings());
  expect(input.getAttribute("aria-invalid")).not.toBe("true");
  expect(document.body.textContent).not.toContain(`${role.label} is required.`);
  expect(listNativeToolOptions).toHaveBeenCalledOnce();
  expect(checkNativeToolCompatibility).not.toHaveBeenCalled();
});

test("fetching ready tools does not enable them; explicit selection keeps independent provider/model identities", async () => {
  const selected = vi.fn();
  const options: NativeToolOption[] = [
    { capabilityName: "image.generate", providerId: "image-provider", providerPluginId: "image-plugin", modelId: "image-target" },
    { capabilityName: "web.search", providerId: "search-provider", providerPluginId: "search-plugin", modelId: "search-target" },
  ];
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: options, catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  let resolve!: (options: NativeToolOptionsPage) => void;
  listNativeToolOptions.mockImplementation(() => new Promise(done => { resolve = done; }));
  profileButton(document, "Fetch image and Web tools").click();
  const signal = listNativeToolOptions.mock.calls.at(-1)![0].signal as AbortSignal;
  dispose(); dispose = undefined;
  expect(signal.aborted).toBe(true);
  resolve({ options: [], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  await Promise.resolve();
  expect(selected).not.toHaveBeenCalled();
});

test("a current provider owned by a different plugin stays distinct from the saved binding", async () => {
  const selected = vi.fn();
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [
    { capabilityName: "image.generate", providerId: "shared-provider", providerPluginId: "current-plugin", modelId: "shared-model" },
  ], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  expect((control as HTMLInputElement).value).toContain("saved selection");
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
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [candidate], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  f.listNativeToolOptions.mockResolvedValue({ options: [{ ...f.candidate, checkScopeDigest: null }], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [candidate], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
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
  let resolve!: (value: NativeToolOptionsPage) => void;
  const oldOperations = { listNativeToolOptions: vi.fn(() => new Promise<NativeToolOptionsPage>(done => { resolve = done; })) };
  const newOperations = { listNativeToolOptions: vi.fn().mockResolvedValue({ options: [candidate], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null }) };
  const [operations, setOperations] = createSignal<Pick<OnboardingOperations, "listNativeToolOptions">>(oldOperations);
  dispose = render(() => <NativeToolFields operations={operations()} value={{ ...nativeToolBindings(),
    imageGenerationProviderId: candidate.providerId, imageGenerationProviderPluginId: candidate.providerPluginId,
    imageGenerationModelId: candidate.modelId }} disabled={false} requireCurrentOptions onBusy={busy} onChange={vi.fn()} />, document.body);
  profileButton(document, "Fetch image and Web tools").click();
  setOperations(newOperations);
  resolve({ options: [candidate], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(busy).toHaveBeenLastCalledWith(true);
  expect(newOperations.listNativeToolOptions).not.toHaveBeenCalled();
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(busy).toHaveBeenLastCalledWith(false));
});

const pageDigest = `sha256:${"c".repeat(64)}`;
const pageCursor = `${pageDigest}:256`;
const laterCandidate: NativeToolOption = { capabilityName: "image.generate", providerId: "vertex-image",
  providerPluginId: "vertex-plugin", modelId: "configured-later-image", compatibility: "supported" };
function firstPage(): NativeToolOptionsPage {
  return { catalogDigest: pageDigest, nextCursor: pageCursor, options: Array.from({ length: 256 }, (_, index) => ({
    capabilityName: "image.generate", providerId: "azure-image", providerPluginId: "azure-plugin", modelId: `image-${index}`, compatibility: "supported",
  })) };
}
function paginationFixture() {
  const selected = vi.fn(), busy = vi.fn();
  const listNativeToolOptions = vi.fn<NonNullable<OnboardingOperations["listNativeToolOptions"]>>()
    .mockResolvedValueOnce(firstPage()).mockResolvedValue({ options: [laterCandidate], catalogDigest: pageDigest, nextCursor: null });
  const operations = { listNativeToolOptions, checkNativeToolCompatibility: vi.fn() };
  const [currentOperations, setOperations] = createSignal<Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility">>(operations);
  dispose = render(() => <NativeToolFields operations={currentOperations()} value={{ ...nativeToolBindings(),
    imageGenerationProviderId: laterCandidate.providerId, imageGenerationProviderPluginId: laterCandidate.providerPluginId,
    imageGenerationModelId: laterCandidate.modelId }} disabled={false} requireCurrentOptions onBusy={busy} onChange={selected} />, document.body);
  return { selected, busy, operations, listNativeToolOptions, setOperations };
}

test("explicit Load more reaches a later provider after 256 choices without enabling tools or checking compatibility", async () => {
  const f = paginationFixture();
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(f.listNativeToolOptions).toHaveBeenCalledOnce();
  expect(f.busy).toHaveBeenLastCalledWith(true);
  expect(document.body.textContent).toContain("The saved selection has not been loaded yet. Load more");
  profileButton(document, "Load more image and Web tools").click();
  await vi.waitFor(() => expect(f.busy).toHaveBeenLastCalledWith(false));
  expect(f.listNativeToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: pageCursor }));
  expect(f.listNativeToolOptions).toHaveBeenCalledTimes(2);
  expect(profileValue(profileControl(document, "Image generation"))).toBe(JSON.stringify([laterCandidate.providerId, laterCandidate.providerPluginId, laterCandidate.modelId]));
  expect(f.selected).not.toHaveBeenCalled();
  expect(f.operations.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect((profileControl(document, "Image generation") as HTMLInputElement).value).not.toContain("saved selection");
});

test.each(["changed digest", "duplicate identity", "failed read"])("%s on continuation preserves selection and requires a new fetch", async failure => {
  const f = paginationFixture();
  if (failure === "failed read") f.listNativeToolOptions.mockRejectedValue(new Error("catalog changed"));
  else f.listNativeToolOptions.mockResolvedValue({ options: failure === "duplicate identity" ? [firstPage().options[0]!] : [laterCandidate],
    catalogDigest: failure === "changed digest" ? `sha256:${"d".repeat(64)}` : pageDigest, nextCursor: null });
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  profileButton(document, "Load more image and Web tools").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Fetch image and Web tools again to refresh the choices"));
  expect(f.busy).toHaveBeenLastCalledWith(true); expect(f.selected).not.toHaveBeenCalled();
  expect(f.listNativeToolOptions).toHaveBeenCalledTimes(2); expect(f.operations.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain("Load more image and Web tools");
});

test("a late continuation cannot overwrite choices after operations replacement", async () => {
  const f = paginationFixture();
  let resolve!: (page: NativeToolOptionsPage) => void;
  f.listNativeToolOptions.mockImplementation(() => new Promise(done => { resolve = done; }));
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  profileButton(document, "Load more image and Web tools").click();
  const newList = vi.fn().mockResolvedValue({ options: [], catalogDigest: `sha256:${"d".repeat(64)}`, nextCursor: null });
  f.setOperations({ listNativeToolOptions: newList });
  resolve({ options: [laterCandidate], catalogDigest: pageDigest, nextCursor: null });
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(f.busy).toHaveBeenLastCalledWith(true); expect(f.selected).not.toHaveBeenCalled();
  expect((profileControl(document, "Image generation") as HTMLInputElement).value).toContain("saved selection");
  profileButton(document, "Fetch image and Web tools").click();
  await vi.waitFor(() => expect(newList).toHaveBeenCalledOnce());
});

test("a successful compatibility check retires the old continuation without repeating the billable call", async () => {
  const f = unverifiedFixture();
  f.listNativeToolOptions.mockResolvedValue({ options: [f.candidate], catalogDigest: pageDigest, nextCursor: pageCursor });
  await f.choose();
  profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(f.selected).toHaveBeenCalledOnce());
  expect(document.body.textContent).toContain("Fetch image and Web tools again to load the remaining choices");
  expect(document.body.textContent).not.toContain("Load more image and Web tools");
  expect(f.listNativeToolOptions).toHaveBeenCalledOnce(); expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
});

test("Load more preserves an explicitly pending alternative to a saved unverified tool", async () => {
  const f = unverifiedFixture();
  const saved: NativeToolOption = { ...f.candidate, modelId: "saved-unverified-target", checkScopeDigest: `sha256:${"b".repeat(64)}` };
  f.external({ ...nativeToolBindings(), imageGenerationProviderId: saved.providerId,
    imageGenerationProviderPluginId: saved.providerPluginId, imageGenerationModelId: saved.modelId });
  f.listNativeToolOptions.mockResolvedValueOnce({ options: [saved, f.candidate], catalogDigest: pageDigest, nextCursor: pageCursor })
    .mockResolvedValue({ options: [laterCandidate], catalogDigest: pageDigest, nextCursor: null });
  await f.choose();
  profileButton(document, "Load more image and Web tools").click();
  await vi.waitFor(() => expect(profileButton(document, "Fetch image and Web tools").disabled).toBe(false));
  expect(profileValue(profileControl(document, "Image generation"))).toBe(JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  profileButton(document, "Check compatibility").click();
  await vi.waitFor(() => expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce());
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledWith(expect.objectContaining({ modelId: f.candidate.modelId }));
});
