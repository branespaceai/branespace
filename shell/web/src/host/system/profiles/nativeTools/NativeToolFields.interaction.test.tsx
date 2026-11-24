import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { NativeToolFields, nativeToolBindings, type NativeToolBindings } from "./NativeToolFields";
import { nativeModelRow, openNativeModels, chooseProfileOption, profileButton, profileControl, profileOptions, profileValue } from "../configuration/profileTestControls";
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
  openNativeModels(document, role.label);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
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
  profileButton(nativeModelRow(document, role.label), "Use model").click();
  openNativeModels(document, role.label);
  expect(selected).toHaveBeenLastCalledWith({ ...saved, [role.provider]: options[2]!.providerId,
    [role.plugin]: options[2]!.providerPluginId, [role.model]: options[2]!.modelId });
  const reopened = profileControl(document, role.label) as HTMLInputElement;
  chooseProfileOption(reopened, "");
  reopened.blur();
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
  openNativeModels(document);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  expect(selected).not.toHaveBeenCalled();
  expect(profileValue(profileControl(document, "Image generation"))).toBe("");
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify(["image-provider", "image-plugin", "image-target"]));
  profileButton(nativeModelRow(document), "Use model").click();
  openNativeModels(document, "Web search");
  chooseProfileOption(profileControl(document, "Web search"), JSON.stringify(["search-provider", "search-plugin", "search-target"]));
  profileButton(nativeModelRow(document, "Web search"), "Use model").click();
  openNativeModels(document, "Web search");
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
  openNativeModels(document);
  await vi.waitFor(() => expect(document.body.textContent).toContain("Your selections are saved"));
  expect(profileValue(profileControl(document, "Image generation"))).toBe(JSON.stringify(["saved-provider", "saved-plugin", "saved-model"]));
  let resolve!: (options: NativeToolOptionsPage) => void;
  listNativeToolOptions.mockImplementation(() => new Promise(done => { resolve = done; }));
  openNativeModels(document);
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
  openNativeModels(document);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  const control = profileControl(document, "Image generation");
  expect((control as HTMLInputElement).value).toContain("saved selection");
  expect(selected).not.toHaveBeenCalled();
  chooseProfileOption(control, JSON.stringify(["shared-provider", "current-plugin", "shared-model"]));
  profileButton(nativeModelRow(document), "Use model").click();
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
      openNativeModels(document);
      await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
      chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([candidate.providerId, candidate.providerPluginId, candidate.modelId]));
    } };
}

test("unverified choices require an explicit billable check before binding and preserve save blocking", async () => {
  const f = unverifiedFixture(); await f.choose();
  expect(document.body.textContent).toContain("This model needs a compatibility check on this connection");
  expect(document.body.textContent).toContain("Charges may apply");
  expect(document.body.textContent).toContain("small blue circle on a white background");
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Check and use model").click(); profileButton(document, "Check and use model").click();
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
  await f.choose(); profileButton(document, "Check and use model").click();
  await vi.waitFor(() => expect(document.querySelector('[role="status"]')).not.toBeNull());
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
  if (state === "outcome_unknown") {
    expect(profileButton(document, "Check and use model").disabled).toBe(true);
    profileButton(document, "Check and use model").click();
    expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
  }
  profileButton(document, "Keep off").click();
  expect(f.selected).not.toHaveBeenCalled(); expect(f.busy).toHaveBeenLastCalledWith(false);
});

test("choosing another model drops the previous candidate’s feedback without checking again", async () => {
  const f = unverifiedFixture();
  const alternative: NativeToolOption = { ...f.candidate, modelId: "another-candidate", compatibility: "supported", evidence: "declared" };
  f.listNativeToolOptions.mockResolvedValue({ options: [f.candidate, alternative], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  f.checkNativeToolCompatibility.mockImplementation(async input => ({ operationId: input.operationId, state: "not_confirmed" }));

  await f.choose();
  const row = nativeModelRow(document);
  profileButton(row, "Check and use model").click();
  await vi.waitFor(() => expect(row.querySelector('[role="status"]')?.textContent).toContain("did not confirm"));
  expect(f.selected).not.toHaveBeenCalled();

  chooseProfileOption(profileControl(row, "Image generation"), JSON.stringify([alternative.providerId, alternative.providerPluginId, alternative.modelId]));
  expect(row.textContent).not.toContain("did not confirm");
  profileButton(row, "Use model").click();
  expect(f.selected).toHaveBeenLastCalledWith(expect.objectContaining({ imageGenerationModelId: alternative.modelId }));
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce();
});

test.each(["dispose", "changed selection"])("late support evidence cannot bind after %s", async change => {
  const f = unverifiedFixture(); let resolve!: (result: { operationId: string; state: "supported" }) => void;
  f.checkNativeToolCompatibility.mockImplementation(() => new Promise(done => { resolve = done; }));
  await f.choose(); profileButton(document, "Check and use model").click();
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
  expect(document.body.textContent).toContain("Refresh models to get a current compatibility check");
  expect(profileButton(document, "Check and use model").disabled).toBe(true);
  profileButton(document, "Check and use model").click();
  expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled(); expect(f.selected).not.toHaveBeenCalled();
});

test("a lost billable-check receipt stays unknown and is not resubmitted by reselecting the same scoped model", async () => {
  const f = unverifiedFixture();
  f.checkNativeToolCompatibility.mockRejectedValue(new Error("lost response"));
  await f.choose(); profileButton(document, "Check and use model").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("The check has no confirmed result"));
  expect(profileButton(document, "Check and use model").disabled).toBe(true);
  profileButton(document, "Keep off").click();
  openNativeModels(document);
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(profileButton(document, "Check and use model").disabled).toBe(true);
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce(); expect(f.selected).not.toHaveBeenCalled();
});

test("fetching a saved unverified binding offers its exact check without changing or reselecting the tool", async () => {
  const f = unverifiedFixture();
  const saved = { ...nativeToolBindings(), imageGenerationProviderId: f.candidate.providerId,
    imageGenerationProviderPluginId: f.candidate.providerPluginId, imageGenerationModelId: f.candidate.modelId };
  f.external(saved);
  openNativeModels(document);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(f.busy).toHaveBeenLastCalledWith(true);
  expect(profileButton(document, "Check and use model").disabled).toBe(false);
  expect(profileButton(document, "Turn off").disabled).toBe(false);
  chooseProfileOption(profileControl(document, "Image generation"), JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Check and use model").click();
  await vi.waitFor(() => expect(f.selected).toHaveBeenCalledOnce());
  expect(f.selected).toHaveBeenLastCalledWith(saved);
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce(); expect(f.busy).toHaveBeenLastCalledWith(false);
});

test("a saved unverified tool can explicitly be turned off without running a check", async () => {
  const f = unverifiedFixture();
  f.external({ ...nativeToolBindings(), imageGenerationProviderId: f.candidate.providerId,
    imageGenerationProviderPluginId: f.candidate.providerPluginId, imageGenerationModelId: f.candidate.modelId });
  openNativeModels(document);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  expect(f.busy).toHaveBeenLastCalledWith(true);
  profileButton(document, "Turn off").click();
  expect(f.selected).toHaveBeenLastCalledWith(nativeToolBindings());
  expect(f.busy).toHaveBeenLastCalledWith(false); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
});

test("recovery resolves a saved model locally and opens provider browsing only on request", async () => {
  const busy = vi.fn(), working = vi.fn(), selected = vi.fn();
  const candidate: NativeToolOption = { capabilityName: "image.generate", providerId: "saved-provider", providerPluginId: "saved-plugin", modelId: "saved-model", compatibility: "supported" };
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [candidate], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  dispose = render(() => {
    const [value, setValue] = createSignal<NativeToolBindings>({ ...nativeToolBindings(), imageGenerationProviderId: candidate.providerId,
      imageGenerationProviderPluginId: candidate.providerPluginId, imageGenerationModelId: candidate.modelId });
    return <NativeToolFields operations={{ listNativeToolOptions }} value={value()} disabled={false} requireCurrentOptions
      onBusy={busy} onWorking={working} onChange={next => { setValue(next); selected(next); }} />;
  }, document.body);
  expect(listNativeToolOptions).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    selections: [{ capabilityName: candidate.capabilityName, providerId: candidate.providerId, providerPluginId: candidate.providerPluginId, modelId: candidate.modelId }],
  }));
  await vi.waitFor(() => expect(busy).toHaveBeenLastCalledWith(false));
  expect(working).toHaveBeenLastCalledWith(false);
  expect(selected).not.toHaveBeenCalled();
  listNativeToolOptions.mockRejectedValueOnce(new Error("discovery unavailable"));
  openNativeModels(document);
  await vi.waitFor(() => expect(document.body.textContent).toContain("Models could not be loaded"));
  expect(busy).toHaveBeenLastCalledWith(true); expect(working).toHaveBeenLastCalledWith(false);
  expect(selected).not.toHaveBeenCalled();
  profileButton(nativeModelRow(document), "Turn off").click();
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
  await vi.waitFor(() => expect(nativeModelRow(document).querySelector<HTMLButtonElement>("header button")!.disabled).toBe(false));
  openNativeModels(document);
  expect(profileButton(document, "Browse provider models").disabled).toBe(false);
  expect(document.body.textContent).toContain("The saved selection is absent from the current choices.");
  expect(selected).not.toHaveBeenCalled(); expect(busy).toHaveBeenLastCalledWith(true);
  profileButton(nativeModelRow(document), "Turn off").click();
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
  setOperations(newOperations);
  resolve({ options: [], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
  await vi.waitFor(() => expect(busy).toHaveBeenLastCalledWith(false));
  expect(newOperations.listNativeToolOptions).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selections: [expect.objectContaining({ modelId: candidate.modelId })] }));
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
    .mockResolvedValueOnce({ options: [], catalogDigest: pageDigest, nextCursor: null }).mockResolvedValueOnce(firstPage()).mockResolvedValue({ options: [laterCandidate], catalogDigest: pageDigest, nextCursor: null });
  const operations = { listNativeToolOptions, checkNativeToolCompatibility: vi.fn() };
  const [currentOperations, setOperations] = createSignal<Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility">>(operations);
  dispose = render(() => <NativeToolFields operations={currentOperations()} value={{ ...nativeToolBindings(),
    imageGenerationProviderId: laterCandidate.providerId, imageGenerationProviderPluginId: laterCandidate.providerPluginId,
    imageGenerationModelId: laterCandidate.modelId }} disabled={false} requireCurrentOptions onBusy={busy} onChange={selected} />, document.body);
  return { selected, busy, operations, listNativeToolOptions, setOperations };
}

test("explicit Load more reaches a later provider after 256 choices without enabling tools or checking compatibility", async () => {
  const f = paginationFixture();
  await vi.waitFor(() => expect(nativeModelRow(document).querySelector<HTMLButtonElement>("header button")!.disabled).toBe(false));
  openNativeModels(document);
  profileButton(document, "Browse provider models").click();
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  expect(f.listNativeToolOptions).toHaveBeenCalledTimes(2);
  expect(f.busy).toHaveBeenLastCalledWith(true);
  expect(document.body.textContent).toContain("Load more models to find the saved selection");
  profileButton(document, "Load more models").click();
  await vi.waitFor(() => expect(f.busy).toHaveBeenLastCalledWith(false));
  expect(f.listNativeToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: pageCursor }));
  expect(f.listNativeToolOptions).toHaveBeenCalledTimes(3);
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
  await vi.waitFor(() => expect(nativeModelRow(document).querySelector<HTMLButtonElement>("header button")!.disabled).toBe(false));
  openNativeModels(document);
  profileButton(document, "Browse provider models").click();
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  profileButton(document, "Load more models").click();
  await vi.waitFor(() => expect(document.body.textContent).toContain("Refresh models to try again"));
  expect(f.busy).toHaveBeenLastCalledWith(true); expect(f.selected).not.toHaveBeenCalled();
  expect(f.listNativeToolOptions).toHaveBeenCalledTimes(3); expect(f.operations.checkNativeToolCompatibility).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain("Load more models");
});

test("a late continuation cannot overwrite choices after operations replacement", async () => {
  const f = paginationFixture();
  let resolve!: (page: NativeToolOptionsPage) => void;
  f.listNativeToolOptions.mockImplementation(() => new Promise(done => { resolve = done; }));
  await vi.waitFor(() => expect(nativeModelRow(document).querySelector<HTMLButtonElement>("header button")!.disabled).toBe(false));
  openNativeModels(document);
  profileButton(document, "Browse provider models").click();
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  profileButton(document, "Load more models").click();
  const newList = vi.fn().mockResolvedValue({ options: [], catalogDigest: `sha256:${"d".repeat(64)}`, nextCursor: null });
  f.setOperations({ listNativeToolOptions: newList });
  resolve({ options: [laterCandidate], catalogDigest: pageDigest, nextCursor: null });
  await vi.waitFor(() => expect(profileButton(document, "Browse provider models").disabled).toBe(false));
  expect(f.busy).toHaveBeenLastCalledWith(true); expect(f.selected).not.toHaveBeenCalled();
  expect((profileControl(document, "Image generation") as HTMLInputElement).value).toContain("saved selection");
  expect(newList).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selections: [expect.objectContaining({ modelId: laterCandidate.modelId })] }));
});

test("a successful compatibility check retires the old continuation without repeating the billable call", async () => {
  const f = unverifiedFixture();
  f.listNativeToolOptions.mockResolvedValue({ options: [f.candidate], catalogDigest: pageDigest, nextCursor: pageCursor });
  await f.choose();
  profileButton(document, "Check and use model").click();
  await vi.waitFor(() => expect(f.selected).toHaveBeenCalledOnce());
  expect(document.body.textContent).toContain("Refresh models to load the remaining choices");
  expect(document.body.textContent).not.toContain("Load more models");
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
  profileButton(document, "Load more models").click();
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  expect(profileValue(profileControl(document, "Image generation"))).toBe(JSON.stringify([f.candidate.providerId, f.candidate.providerPluginId, f.candidate.modelId]));
  expect(f.selected).not.toHaveBeenCalled(); expect(f.checkNativeToolCompatibility).not.toHaveBeenCalled();
  profileButton(document, "Check and use model").click();
  await vi.waitFor(() => expect(f.checkNativeToolCompatibility).toHaveBeenCalledOnce());
  expect(f.checkNativeToolCompatibility).toHaveBeenCalledWith(expect.objectContaining({ modelId: f.candidate.modelId }));
});

test("opening two pickers shares discovery, ranks evidence, and animates only the explicitly checked tool", async () => {
  const scope = "sha256:" + "1".repeat(64);
  const options: NativeToolOption[] = [];
  for (const capabilityName of ["image.generate", "web.search"] as const) {
    for (const [modelId, evidence] of [["a-other", "account"], ["z-chat", "suggested"], ["checked", "checked"]] as const) {
      options.push({ capabilityName, providerId: capabilityName + "-provider", providerPluginId: "owner",
        modelId, catalogProviderId: "chat-account", evidence,
        compatibility: evidence === "checked" ? "supported" : "unverified", checkScopeDigest: scope });
    }
  }
  const listNativeToolOptions = vi.fn().mockResolvedValue({ options, catalogDigest: pageDigest, nextCursor: null });
  let settle!: () => void;
  const checkNativeToolCompatibility = vi.fn<NonNullable<OnboardingOperations["checkNativeToolCompatibility"]>>(
    input => new Promise(resolve => { settle = () => resolve({ operationId: input.operationId, state: "not_confirmed" }); }));
  const changed = vi.fn();
  dispose = render(() => <NativeToolFields operations={{ listNativeToolOptions, checkNativeToolCompatibility }}
    value={nativeToolBindings()} chatModel={{ providerId: "chat-account", modelId: "z-chat" }} disabled={false} onChange={changed} />, document.body);
  expect(listNativeToolOptions).not.toHaveBeenCalled();
  openNativeModels(document);
  await vi.waitFor(() => expect(profileButton(document, "Refresh models").disabled).toBe(false));
  openNativeModels(document, "Web search");
  for (const [label, capability] of [["Image generation", "image.generate"], ["Web search", "web.search"]] as const) {
    const input = profileControl(document, label);
    const items = profileOptions(input);
    expect(profileValue(input)).toBe(JSON.stringify([capability + "-provider", "owner", "checked"]));
    expect(items.map(item => item.textContent)).toEqual(["Off", expect.stringContaining("Previously checked"),
      expect.stringContaining("Provider lists this tool · your chat model"), expect.stringContaining("Account model")]);
    chooseProfileOption(input, JSON.stringify([capability + "-provider", "owner", "z-chat"]));
  }
  expect(listNativeToolOptions).toHaveBeenCalledOnce();
  expect(changed).not.toHaveBeenCalled();
  expect(checkNativeToolCompatibility).not.toHaveBeenCalled();
  const image = profileButton(nativeModelRow(document), "Check and use model");
  const web = profileButton(nativeModelRow(document, "Web search"), "Check and use model");
  web.click();
  expect(web.getAttribute("aria-busy")).toBe("true");
  expect(web.querySelector<HTMLElement>(".ui-async-button__spinner")!.hidden).toBe(false);
  expect(image.querySelector<HTMLElement>(".ui-async-button__spinner")!.hidden).toBe(true);
  image.click(); web.click();
  expect(checkNativeToolCompatibility).toHaveBeenCalledOnce();
  expect(checkNativeToolCompatibility.mock.calls[0]![0].capabilityName).toBe("web.search");
  settle();
  await vi.waitFor(() => expect(nativeModelRow(document, "Web search").textContent).toContain("did not confirm"));
  expect(nativeModelRow(document, "Web search").textContent).not.toContain("before using it");
  expect(nativeModelRow(document).textContent).not.toContain("did not confirm");
  expect(changed).not.toHaveBeenCalled();
});
