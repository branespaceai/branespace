import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";
import { CHOICES, DRAFT, OPTIONS, PRESET_ID, REVISION, SOURCE, TOOL_OPTIONS, UUID } from "../../../../../test-support/functionTools";
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import { INSTRUCTION_CONTEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS,
  FunctionToolOptionsReadError, type FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileServices } from "../functionTools/functionToolProfilesController";
import { AgentToolsFields, type AgentToolsDraft } from "./AgentToolsFields";
import { profileButton, profileControl, profileOptions, chooseProfileOption } from "./profileTestControls";

let dispose: (() => void) | undefined;
afterEach(() => {
  dispose?.(); dispose = undefined;
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function delayedResponse<T>(value: T, milliseconds: number, signal?: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(signal?.reason); };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve(value);
    }, milliseconds);
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
  });
}

function fixture(mode?: "suggested" | "checked") {
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(), listFunctionToolProfiles: vi.fn(),
    inspectFunctionToolProfile: vi.fn(), deleteFunctionToolProfile: vi.fn(),
    createFunctionToolProfile: vi.fn(), replaceFunctionToolProfile: vi.fn(),
    listFunctionToolCompositionOptions: vi.fn<FunctionToolProfileOperations["listFunctionToolCompositionOptions"]>()
      .mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi.fn<FunctionToolProfileOperations["listFunctionToolOptions"]>()
      .mockResolvedValue({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] }),
  } satisfies FunctionToolProfileOperations;
  const remote = {
    listRemoteSources: vi.fn<RemoteToolOperations["listRemoteSources"]>().mockResolvedValue({
      sources: [{ sourceId: SOURCE, publicName: "Installed MCP integration", state: "declared",
        originClass: "plugin_facet", revision: 1, connectionId: null, connectionTypeId: "fixture.mcp.public",
        endpointSettingField: "endpoint", authenticationClass: "none", ownerPluginId: "fixture.mcp" }],
      limit: 50, returnedCount: 1, nextAfterSourceId: null,
    }),
    inspectLatestRemoteCatalog: vi.fn(), discoverRemoteCatalog: vi.fn(), authorizeRemoteCatalog: vi.fn(),
  };
  const connections = { listConnections: vi.fn<ConnectionOperations["listConnections"]>()
    .mockResolvedValue({ schemaVersion: 1, connections: [], returnedCount: 0, defaults: [], defaultCount: 0 }) };
  const services: FunctionToolProfileServices = { profiles,
    remoteTools: remote as unknown as RemoteToolOperations,
    connections: connections as unknown as ConnectionOperations };
  const changed = vi.fn<(draft: AgentToolsDraft) => void>(), busy = vi.fn();
  const [model, setModel] = createSignal(DRAFT.modelId);
  return {
    profiles, remote, connections, changed, busy, setModel,
    mount(onChooseModel?: () => void, renderModelCheck?: () => string) {
      dispose = render(() => <AgentToolsFields services={services}
        agentProviderId={DRAFT.agentProviderId} modelProviderId={DRAFT.modelProviderId} modelId={model()}
        presetId={PRESET_ID} presetRevision={REVISION} disabled={false} hasNativeTools={mode === "suggested"}
        input={mode === "checked" ? { mode: UNIFIED_FUNCTION_TOOLS, checkedGeneration: CHOICES.hostGenerationId } : undefined}
        onChooseModel={onChooseModel} renderModelCheck={renderModelCheck} onChange={changed} onBusyChange={busy} />, document.body);
    },
  };
}

describe("Agent tool options with installed MCP integration and no connections", () => {
  test("rechecks the default for a different model and respects a manual choice", async () => {
    const f = fixture();
    const textModel = "another-model";
    f.profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) => ({
      ...CHOICES, executionProfile, modelOptions: executionProfile === TEXT_FUNCTION_TOOLS
        ? [...CHOICES.modelOptions, { ...CHOICES.modelOptions[0]!, modelId: textModel }] : CHOICES.modelOptions,
    }));
    f.mount();
    const control = profileControl(document, "Conversation inputs for tools");
    await vi.waitFor(() => expect(control.dataset.value).toBe(OPTIONAL_CONTEXT_FUNCTION_TOOLS));
    f.setModel(textModel);
    await vi.waitFor(() => expect(control.dataset.value).toBe(TEXT_FUNCTION_TOOLS));
    f.setModel(DRAFT.modelId);
    await vi.waitFor(() => expect(control.dataset.value).toBe(OPTIONAL_CONTEXT_FUNCTION_TOOLS));
    chooseProfileOption(control, TEXT_FUNCTION_TOOLS);
    f.setModel(textModel);
    await vi.waitFor(() => expect(f.profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ modelId: textModel, executionProfile: TEXT_FUNCTION_TOOLS })));
    f.setModel(DRAFT.modelId);
    await vi.waitFor(() => expect(f.profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ modelId: DRAFT.modelId, executionProfile: TEXT_FUNCTION_TOOLS })));
  });

  test.each([true, false])("automatically uses the inputs supported by this model and engine (file support %s)", async acceptsFiles => {
    const f = fixture();
    f.profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) =>
      acceptsFiles || executionProfile === TEXT_FUNCTION_TOOLS ? CHOICES : { ...CHOICES, modelOptions: [] });
    f.mount();
    await vi.waitFor(() => expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    expect(f.profiles.listFunctionToolCompositionOptions.mock.calls.map(([query]) => query.executionProfile))
      .toEqual(acceptsFiles ? [OPTIONAL_CONTEXT_FUNCTION_TOOLS] : [OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS]);
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledWith(expect.objectContaining({
      executionProfile: acceptsFiles ? OPTIONAL_CONTEXT_FUNCTION_TOOLS : TEXT_FUNCTION_TOOLS,
    }));
    expect(profileButton(document, "Conversation inputs").getAttribute("aria-expanded")).toBe(String(!acceptsFiles));
    if (!acceptsFiles) expect(document.body.textContent).toContain("can’t inspect images");
  });

  test.each([
    { name: "model", files: true, text: true },
    { name: "engine", files: false, text: false },
    { name: "model with a text-only engine", files: false, text: true },
    { name: "model with a files-only engine", files: true, text: false },
    { name: "model with a text-only provider", files: true, text: true, textOnly: true },
    { name: "provider with no examples", files: true, text: true, textOnly: true, empty: true },
  ])("explains an incompatible $name and takes the user to the right choice", async ({ files, text, textOnly, empty }) => {
    const f = fixture(), navigate = vi.fn(), review = vi.fn(() => "Review model check");
    f.profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) => ({
      ...CHOICES, executionProfile,
      agentOptions: (executionProfile === TEXT_FUNCTION_TOOLS ? text : files) ? CHOICES.agentOptions : [],
      modelOptions: empty || (textOnly && executionProfile !== TEXT_FUNCTION_TOOLS) ? [] : CHOICES.modelOptions.map(item => ({ ...item, modelId: "fixture-eligible" })),
    }));
    f.mount(navigate, review);
    const label = files || text ? "Choose a compatible chat model" : "Choose a compatible engine";
    await vi.waitFor(() => expect(profileButton(document, label)).toBeTruthy());
    expect(document.body.textContent).toContain("You can skip these tools");
    expect(document.body.textContent).not.toContain("fixture-eligible");
    if (files || text) {
      expect(document.body.textContent).toContain(files && !textOnly ? "Text and files" : "Text only");
      expect(document.body.textContent).toContain("Review model check");
      expect(review).toHaveBeenCalledExactlyOnceWith(files && !textOnly ? OPTIONAL_CONTEXT_FUNCTION_TOOLS : TEXT_FUNCTION_TOOLS, CHOICES.hostGenerationId);
    } else expect(review).not.toHaveBeenCalled();
    profileButton(document, label).click();
    expect(navigate).toHaveBeenCalledOnce();
    expect(f.profiles.listFunctionToolOptions).not.toHaveBeenCalled();
  });

  test("distinguishes conversation input modes and preserves the exact selected contract", async () => {
    const f = fixture();
    f.mount();
    await vi.waitFor(() => expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce());
    profileButton(document, "Conversation inputs").click();
    const control = profileControl(document, "Conversation inputs for tools");
    await vi.waitFor(() => expect(control.hasAttribute("disabled")).toBe(false));
    expect(profileOptions(control).map(option => option.textContent?.trim())).toEqual([
      "Unified tools, text and files", "Text and files · separate agent instructions", "Text only", "Text and files",
    ]);
    chooseProfileOption(control, INSTRUCTION_CONTEXT_FUNCTION_TOOLS);
    await vi.waitFor(() => expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledTimes(2));
    expect(f.profiles.listFunctionToolCompositionOptions).toHaveBeenCalledTimes(2);
    await vi.waitFor(() => expect(f.profiles.listFunctionToolCompositionOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ executionProfile: INSTRUCTION_CONTEXT_FUNCTION_TOOLS }),
    ));
    expect(f.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("preserves selections on an unconfirmed mode until the user removes them", async () => {
    const f = fixture();
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain("1 available"));
    document.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!.click();
    f.profiles.listFunctionToolCompositionOptions.mockResolvedValue({ ...CHOICES, modelOptions: [] });
    profileButton(document, "Conversation inputs").click();
    chooseProfileOption(profileControl(document, "Conversation inputs for tools"), TEXT_FUNCTION_TOOLS);
    await vi.waitFor(() => expect(profileButton(document, "Remove selected tools")).toBeTruthy());
    expect(f.changed.mock.calls.at(-1)![0]).toMatchObject({ names: ["Read notes"], issue: expect.any(String), selection: undefined });
    profileButton(document, "Remove selected tools").click();
    expect(f.changed.mock.calls.at(-1)![0]).toMatchObject({ names: [], issue: undefined, selection: undefined });
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce();
  });

  test("both successful reads can take their own time without reporting a connection error", async () => {
    vi.useFakeTimers();
    const f = fixture();
    f.profiles.listFunctionToolCompositionOptions.mockImplementation(query => delayedResponse(CHOICES, 3_000, query.signal));
    f.profiles.listFunctionToolOptions.mockImplementation(query =>
      delayedResponse({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] }, 6_000, query.signal));
    f.mount();
    await vi.advanceTimersByTimeAsync(0);
    expect(f.profiles.listFunctionToolCompositionOptions).toHaveBeenCalledOnce();
    expect(f.profiles.listFunctionToolOptions).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce();
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledWith(expect.objectContaining({
      remoteCatalogOperationIds: [], presetId: PRESET_ID, presetRevision: REVISION,
    }));
    await vi.advanceTimersByTimeAsync(5_000);
    expect(f.profiles.listFunctionToolOptions.mock.calls[0]![0].signal?.aborted).toBe(false);
    expect(f.busy).toHaveBeenLastCalledWith(true);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(document.body.textContent).toContain("0 selected · 1 available");
    expect(document.body.textContent).toContain("No active MCP connections");
    expect(document.body.textContent).not.toContain("could not be loaded");
    expect(document.body.textContent).not.toContain("timed out");
    expect(f.busy).toHaveBeenLastCalledWith(false);
    expect(f.remote.inspectLatestRemoteCatalog).not.toHaveBeenCalled();
    expect(f.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(f.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(f.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("a tool options timeout is reported as a timeout and remains retryable", async () => {
    vi.useFakeTimers();
    const f = fixture();
    f.profiles.listFunctionToolCompositionOptions.mockImplementation(query => delayedResponse(CHOICES, 3_000, query.signal));
    f.profiles.listFunctionToolOptions.mockImplementation(query => delayedResponse(OPTIONS, 9_000, query.signal));
    f.mount();
    await vi.advanceTimersByTimeAsync(3_000);
    await vi.advanceTimersByTimeAsync(7_999);
    expect(document.body.textContent).not.toContain("timed out");
    await vi.advanceTimersByTimeAsync(1);
    expect(document.body.textContent).toContain("Loading tool options timed out. Try again.");
    expect(document.body.textContent).not.toContain("Check the selected model and connections");
    expect(f.busy).toHaveBeenLastCalledWith(false);
    expect(profileButton(document, "Browse installed tools").disabled).toBe(false);
  });

  test.each(["suggested", "checked"] as const)("a %s Unified mode needs explicit confirmation to save without app tools", async mode => {
    const f = fixture(mode);
    f.profiles.listFunctionToolOptions.mockResolvedValue({
      ...OPTIONS, modelContractId: "model.infer.contextual_tools.v4", presetId: PRESET_ID, presetRevision: REVISION, options: [TOOL_OPTIONS[0]!],
    });
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain("0 selected · 1 available"));
    profileButton(document, "Conversation inputs").click();
    expect(profileControl(document, "Conversation inputs for tools").dataset.value).toBe(UNIFIED_FUNCTION_TOOLS);
    const draft = () => f.changed.mock.calls.at(-1)![0];
    expect(draft().selection).toBeUndefined();
    await expect(draft().prepare!()).resolves.toBe(true);
    const confirm = profileControl(document, "Use Unified inputs for app conversations without adding tools");
    confirm.click();
    await vi.waitFor(() => expect(draft().selection).toEqual({
      executionProfile: UNIFIED_FUNCTION_TOOLS, snapshotId: OPTIONS.snapshotId, bindingIds: [],
    }));
    confirm.click();
    expect(draft().selection).toBeUndefined();
    expect(f.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(f.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an explicit Unified mode needs a current snapshot even with zero available tools", async () => {
    vi.useFakeTimers();
    const f = fixture();
    const unified = { ...OPTIONS, modelContractId: "model.infer.contextual_tools.v4" as const,
      presetId: PRESET_ID, presetRevision: REVISION, options: [] };
    f.mount();
    await vi.advanceTimersByTimeAsync(0);
    f.profiles.listFunctionToolOptions.mockResolvedValue(unified);
    profileButton(document, "Conversation inputs").click();
    chooseProfileOption(profileControl(document, "Conversation inputs for tools"), UNIFIED_FUNCTION_TOOLS);
    await vi.advanceTimersByTimeAsync(0);
    const draft = () => f.changed.mock.calls.at(-1)![0];
    expect(draft().selection).toEqual({
      executionProfile: UNIFIED_FUNCTION_TOOLS, snapshotId: OPTIONS.snapshotId, bindingIds: [],
    });
    await vi.advanceTimersByTimeAsync(61_000);
    expect(draft().selection).toBeUndefined();
    f.profiles.listFunctionToolOptions.mockRejectedValueOnce(new Error("Stale profile"));
    await expect(draft().prepare!()).resolves.toBe(false);
    expect(draft().selection).toBeUndefined();
    expect(draft().issue).toBeTruthy();
    f.profiles.listFunctionToolOptions.mockResolvedValue({ ...unified, snapshotId: UUID("1") });
    await expect(draft().prepare!()).resolves.toBe(true);
    expect(f.profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({
      executionProfile: UNIFIED_FUNCTION_TOOLS, presetId: PRESET_ID, presetRevision: REVISION, remoteCatalogOperationIds: [],
    }));
    expect(draft().selection).toMatchObject({ snapshotId: UUID("1"), bindingIds: [] });
  });

  test("unsupported Unified cannot silently save an ordinary Agent", async () => {
    const f = fixture();
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain("0 selected · 1 available"));
    f.profiles.listFunctionToolCompositionOptions.mockResolvedValue({ ...CHOICES, modelOptions: [] });
    profileButton(document, "Conversation inputs").click();
    chooseProfileOption(profileControl(document, "Conversation inputs for tools"), UNIFIED_FUNCTION_TOOLS);
    await vi.waitFor(() => expect(document.body.textContent).toContain("To continue without Unified"));
    const draft = () => f.changed.mock.calls.at(-1)![0];
    expect(draft().issue).toBeTruthy();
    await expect(draft().prepare!()).resolves.toBe(false);
    profileControl(document, "Use Unified inputs for app conversations without adding tools").click();
    expect(draft()).toMatchObject({ selection: undefined, issue: undefined });
    await expect(draft().prepare!()).resolves.toBe(true);
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce();
  });

  test("empty options are valid and allow saving an Agent without tools", async () => {
    const f = fixture();
    f.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, options: [] });
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain("0 selected · 0 available"));
    expect(document.body.textContent).toContain("You can continue without tools.");
    expect(document.body.textContent).not.toContain("could not be loaded");
    const draft = f.changed.mock.calls.at(-1)![0];
    expect(draft).toMatchObject({ names: [], selection: undefined, issue: undefined });
    await expect(draft.prepare!()).resolves.toBe(true);
    expect(f.profiles.listFunctionToolOptions).toHaveBeenCalledOnce();
  });

  test("an expired connection list explains the recovery without starting discovery", async () => {
    const f = fixture();
    f.profiles.listFunctionToolOptions.mockRejectedValue(new FunctionToolOptionsReadError("connections_changed"));
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain(
      "A selected connection’s tool list has expired or changed. Load that connection’s tools below, then review your selections."));
    expect(f.busy).toHaveBeenLastCalledWith(false);
    expect(profileButton(document, "Browse installed tools").disabled).toBe(false);
    expect(f.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(f.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(f.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(f.profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test.each(["composition", "options"] as const)("a genuine %s failure remains visible", async stage => {
    const f = fixture();
    const failingRead = stage === "composition" ? f.profiles.listFunctionToolCompositionOptions : f.profiles.listFunctionToolOptions;
    failingRead.mockRejectedValue(new Error("fixture unavailable"));
    f.mount();
    await vi.waitFor(() => expect(document.body.textContent).toContain(
      "Tool options could not be loaded. Check the selected model and connections, then try again."));
    expect(document.body.textContent).not.toContain("timed out");
    expect(f.busy).toHaveBeenLastCalledWith(false);
    expect(profileButton(document, "Browse installed tools").disabled).toBe(false);
  });
});
