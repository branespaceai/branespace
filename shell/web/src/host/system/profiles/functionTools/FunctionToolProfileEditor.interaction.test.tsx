import { profileStep } from "../configuration/profileTestControls";
import { onMount } from "solid-js";
import { render } from "solid-js/web";
import {
  afterEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  CHOICES,
  CONNECTION,
  DRAFT,
  OPTIONS,
  REVISION,
  SOURCE,
  TOOL_OPTIONS,
  UUID,
  fixtureProfile,
} from "../../../../../test-support/functionTools";
import { agenticRuntimeOperations } from "../../../../bridge/agents/agenticClient";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
  FunctionToolOptionsReadError,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
} from "../../../../contracts/functionTools/functionTools";
import { createSystemProfilesController } from "../catalog/systemProfilesController";
import { AgentToolsFields } from "../configuration/AgentToolsFields";
import { SystemRunProfileEditor } from "../runs/SystemRunProfileEditor";
import {
  button,
  change,
  browseConnectedTools, chooseComposition, connectionRows, chooseConnection,
  COMPACTION_CATALOG,
  COMPACTION_SELECTION,
  disposers,
  finishButton,
  fixture,
  input,
  loadConnection,
  loadTools,
  select, profileOptions, profileValue,
} from "./functionToolProfileEditor.test.fixture";

vi.mock("../../../../bridge/agents/agenticClient", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>();
  return { ...actual, agenticRuntimeOperations: { ...actual.agenticRuntimeOperations, listProviders: vi.fn() } };
});

afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("function-tool Profile editor", () => {
  test.each([true, false])("defaults and saves input support from the chosen engine and model (file support %s)", async files => {
    const { host, profiles } = fixture();
    const fileModel = CHOICES.modelOptions[0]!;
    const textModel = { ...fileModel, providerId: "fixture.text.provider", providerPluginId: "fixture.text" };
    const textEngine = { providerId: "fixture.text.engine", providerPluginId: "fixture.other" };
    profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) => ({
      ...CHOICES, executionProfile,
      modelOptions: executionProfile === OPTIONAL_CONTEXT_FUNCTION_TOOLS ? [fileModel] : [fileModel, textModel],
      agentOptions: executionProfile === OPTIONAL_CONTEXT_FUNCTION_TOOLS ? CHOICES.agentOptions : [...CHOICES.agentOptions, textEngine],
    }));
    change(input(host, "Profile name"), DRAFT.displayName);
    button(host, "Next").click();
    const mode = select(host, "Function-tool input support");
    const engine = select(host, "Agent provider");
    const model = select(host, "Function-tool model");
    await vi.waitFor(() => expect(engine.hasAttribute("disabled")).toBe(false));
    expect(profileValue(mode)).toBe("");
    change(engine, textEngine.providerId);
    change(model, JSON.stringify([fileModel.providerId, fileModel.modelId]));
    expect(profileValue(mode)).toBe(TEXT_FUNCTION_TOOLS);
    change(engine, DRAFT.agentProviderId);
    expect(profileValue(mode)).toBe(OPTIONAL_CONTEXT_FUNCTION_TOOLS);
    const chosen = files ? fileModel : textModel;
    change(model, JSON.stringify([chosen.providerId, chosen.modelId]));
    const expected = files ? OPTIONAL_CONTEXT_FUNCTION_TOOLS : TEXT_FUNCTION_TOOLS;
    expect(profileValue(mode)).toBe(expected);
    expect(profiles.listFunctionToolCompositionOptions).toHaveBeenCalledTimes(2);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    change(select(host, "Context compaction"), COMPACTION_SELECTION.compactionProviderId);
    change(select(host, "Function-tool computer"), CHOICES.computerOptions[0]!.computerSelectionId);
    finishButton(host).click();
    await vi.waitFor(() => expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({
      executionProfile: expected, modelProviderId: chosen.providerId, modelId: chosen.modelId,
    })));
  });

  test("keeps a saved text-only choice and defaults a newly selected multimodal model to files", async () => {
    const { host, profiles } = fixture(fixtureProfile());
    const original = CHOICES.modelOptions[0]!;
    const alternate = { ...original, modelId: "another-file-model" };
    profiles.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) => ({
      ...CHOICES, executionProfile, modelOptions: [original, alternate],
    }));
    await vi.waitFor(() => expect(button(host, "Next").disabled).toBe(false));
    button(host, "Next").click();
    const model = select(host, "Function-tool model"), mode = select(host, "Function-tool input support");
    await vi.waitFor(() => expect(model.hasAttribute("disabled")).toBe(false));
    expect(profileValue(mode)).toBe(TEXT_FUNCTION_TOOLS);
    change(model, JSON.stringify([alternate.providerId, alternate.modelId]));
    expect(profileValue(mode)).toBe(OPTIONAL_CONTEXT_FUNCTION_TOOLS);
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("chooses connection tools, reviews changes, and saves on one screen", async () => {
    const preset = fixtureProfile({ functionToolBindings: [] });
    const { host, profiles, saved } = fixture(preset, true, true);
    await vi.waitFor(() => expect(input(host, "Select tool Read notes")).not.toBeNull());
    expect(host.querySelector(".profile-wizard__intro")?.textContent).toContain("Tools for " + preset.displayName);
    expect(host.querySelector('[aria-label="Go to profile step"]')).toBeNull();
    input(host, "Select tool Read notes").click();
    expect(host.querySelector('[aria-label="Tool selection changes"]')?.textContent).toContain("Read notes");
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    const save = button(host, "Save and review permissions");
    await vi.waitFor(() => expect(save.disabled).toBe(false));
    save.click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce();
  });

  test.each([
    [TEXT_FUNCTION_TOOLS, "Text only"],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, "Text and files"],
    [INSTRUCTION_CONTEXT_FUNCTION_TOOLS, "Text and files · separate agent instructions"],
    [UNIFIED_FUNCTION_TOOLS, "Unified tools, text and files"],
    [CONTEXTUAL_FUNCTION_TOOLS, "Files required"],
  ] as const)("distinguishes input support without changing the saved %s mode", async (executionProfile, label) => {
    const { host, profiles } = fixture(fixtureProfile({ executionProfile }));
    await vi.waitFor(() => expect(profiles.listFunctionToolCompositionOptions).toHaveBeenCalled());
    const control = select(host, "Function-tool input support");
    await vi.waitFor(() => expect(control.hasAttribute("disabled")).toBe(false));
    expect(control.textContent).toBe(label);
    const options = profileOptions(control);
    expect(options).toHaveLength(executionProfile === CONTEXTUAL_FUNCTION_TOOLS ? 5 : 4);
    const labels = options.map(option => option.textContent?.trim());
    expect(new Set(labels).size).toBe(options.length);
    expect(options.filter(option => option.dataset.value === CONTEXTUAL_FUNCTION_TOOLS)).toHaveLength(
      executionProfile === CONTEXTUAL_FUNCTION_TOOLS ? 1 : 0,
    );
    expect(profileValue(control)).toBe(executionProfile);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("the Agent wizard renews expired options on Finish without losing three explicit remote selections", async () => {
    vi.useFakeTimers();
    const context = fixture();
    disposers.pop()!();
    context.host.replaceChildren();
    vi.mocked(agenticRuntimeOperations.listProviders).mockResolvedValue({
      ...COMPACTION_CATALOG,
    });
    let load = 0;
    const definitions = ["docs", "execute", "search"].map((name, index) => ({
      ...TOOL_OPTIONS[1]!, remoteToolId: name, publicName: name,
      selectionKey: `sha256:${String(index + 1).repeat(64)}`,
    }));
    context.profiles.listFunctionToolOptions.mockImplementation(async () => ({
      ...OPTIONS, modelContractId: "model.infer.contextual_tools.v2", snapshotId: UUID(String(++load)),
      options: definitions.map((item, index) => ({ ...item,
        bindingId: UUID(String(load * 3 + index)),
      })),
    }));
    const submit = vi.fn();
    disposers.push(render(() => {
      const controller = createSystemProfilesController({
        profiles: undefined, error: undefined, loading: false,
        operations: undefined, agenticHost: undefined,
      });
      controller.setCompositionDisplayName("Existing Agent");
      controller.setAgentProviderId(DRAFT.agentProviderId);
      controller.setModelProviderId(DRAFT.modelProviderId);
      controller.setModelId(DRAFT.modelId);
      controller.setCompactionProviderId(COMPACTION_SELECTION.compactionProviderId);
      controller.setComputerSelectionId(CHOICES.computerOptions[0]!.computerSelectionId);
      // Discovery supplies compatible choices after the initial access reset.
      onMount(() => controller.setSequentialOptions({
        hostGenerationId: CHOICES.hostGenerationId, agentProviderId: DRAFT.agentProviderId,
        modelOptions: [{ modelProviderId: DRAFT.modelProviderId, modelId: DRAFT.modelId,
          modelProviderClass: "cloud_api", modelDataEgressClass: "external" }],
        memoryDisabledAvailable: true, memoryBoundOptions: [],
        computerOptions: CHOICES.computerOptions.map((item) => ({ ...item, descriptor: {} })),
      }));
      return <SystemRunProfileEditor family="sequential" createMode={false} makeDefault={false}
        operationsAvailable agenticHostAvailable controller={controller} functionTools={context.services}
        onFamilyChange={vi.fn()} onMakeDefaultChange={vi.fn()} onCancel={vi.fn()} onSubmit={submit} />;
    }, context.host));
    const { host } = context;
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    profileStep(host, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    browseConnectedTools(host);
    await vi.waitFor(() => expect(connectionRows(host).length).toBe(1));
    chooseConnection(host);
    button(host, "Load tools").click();
    await vi.waitFor(() => expect(input(host, "Select tool docs")).not.toBeNull());
    for (const name of ["docs", "execute", "search"]) input(host, `Select tool ${name}`).click();
    button(host, "Next").click();
    expect(host.querySelector('.profile-wizard__progress small')?.textContent).toBe("Review");
    expect(submit).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(61_000);
    const expiredLoad = load;
    expect(button(host, "Finish").disabled).toBe(false);
    button(host, "Finish").click();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(load).toBeGreaterThan(expiredLoad);
    expect(submit).toHaveBeenCalledWith({
      executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS, snapshotId: UUID(String(load)),
      bindingIds: [0, 1, 2].map((index) => UUID(String(load * 3 + index))),
    }, expect.objectContaining({ imageGenerationProviderId: null, webSearchProviderId: null }));
    expect(host.textContent).toContain("3 selected · 3 available");
    expect(host.textContent).not.toContain("Tool options expired");
    expect(host.textContent).not.toContain("Needs review");
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("the Agent editor loads connection tools in one action without selecting or saving them", async () => {
    const context = fixture();
    disposers.pop()!();
    context.host.replaceChildren();
    const draft = vi.fn();
    disposers.push(render(() => <AgentToolsFields services={context.services}
      agentProviderId={DRAFT.agentProviderId} modelProviderId={DRAFT.modelProviderId} modelId={DRAFT.modelId}
      disabled={false} onChange={draft} onBusyChange={vi.fn()} />, context.host));
    const { host, profiles, remote } = context;
    await vi.waitFor(() => expect(connectionRows(host).length).toBe(1));
    chooseConnection(host);
    expect(select(host, "Connection account")).toBeNull();
    await loadConnection(host);
    expect(host.textContent).toContain("0 selected · 2 available");
    expect(host.textContent).toContain("Choose individual tools below to use Fixture MCP · Fixture connection in this profile.");
    expect(draft).toHaveBeenLastCalledWith(expect.objectContaining({ names: [], selection: undefined }));
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(host.querySelector('table[aria-label="Available tools"]')).not.toBeNull();
    expect(host.querySelector('.function-tool-description')).toBeNull();
    input(host, "Select tool Remote lookup").click();
    expect(connectionRows(host)[0]!.textContent).toContain("1 tool in this profile");
    expect(host.textContent).not.toContain("Choose individual tools below to use");
    expect(draft).toHaveBeenLastCalledWith(expect.objectContaining({
      names: ["Remote lookup"], selection: expect.objectContaining({ snapshotId: OPTIONS.snapshotId, bindingIds: [TOOL_OPTIONS[1]!.bindingId] }),
    }));
    change(input(host, "Search tools"), "notes");
    expect(input(host, "Select tool Remote lookup")).toBeNull();
    expect(host.textContent).toContain("1 selected · 2 available");
    change(input(host, "Search tools"), "");
    expect(input(host, "Select tool Remote lookup").checked).toBe(true);
    button(host, "Details for Remote lookup").click();
    expect(host.querySelector('.function-tool-description')?.textContent).toContain("<script>untrusted description</script>");
    expect(host.querySelector("script")).toBeNull();
    expect(button(host, "Details for Remote lookup").getAttribute("aria-expanded")).toBe("true");
    button(host, "Details for Remote lookup").click();
    expect(host.querySelector('.function-tool-description')).toBeNull();
  });

  test("the separate setup dialog advances when the saved OAuth status arrives", async () => {
    const { host, remote, connections } = fixture(undefined, true);
    await chooseComposition(host);
    const status = await connections.inspectOAuthAuthorization();
    let resolve!: (value: unknown) => void;
    connections.inspectOAuthAuthorization.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
    button(host, "Set up Fixture MCP · Fixture connection").click();
    await vi.waitFor(() => expect(remote.inspectRemoteClientSelection).toHaveBeenCalledOnce());
    resolve(status);
    await vi.waitFor(() => expect(document.querySelector<HTMLElement>('[aria-label="Tools step"]')?.hidden).toBe(false));
    await vi.waitFor(() => expect(button(document.body, "Discover tools").disabled).toBe(false));
    expect(host.querySelector(".remote-tool-setup")).toBeNull();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("offers only enabled MCP sources with an active matching connection", async () => {
    const { host, remote, connections } = fixture();
    await chooseComposition(host);
    const page = await remote.listRemoteSources();
    const source = page.sources[0];
    const connectionPage = await connections.listConnections();
    const connection = connectionPage.connections[0];
    connections.listConnections.mockResolvedValue({
      connections: [
        connection,
        { ...connection, connectionId: "disabled", status: "disabled" },
        { ...connection, connectionId: "deleted", status: "deleted" },
        { ...connection, connectionId: "wrong-type", connectionTypeId: "other" },
      ],
    });
    remote.listRemoteSources.mockResolvedValue({
      ...page,
      sources: [
        source,
        { ...source, sourceId: "declared", publicName: "Declared MCP", state: "declared", originClass: "plugin_facet", connectionId: null },
        { ...source, sourceId: "disabled-source", state: "disabled" },
        { ...source, sourceId: "deleted-source", state: "deleted" },
        { ...source, sourceId: "disabled-connection", connectionId: "disabled" },
        { ...source, sourceId: "deleted-connection", connectionId: "deleted" },
        { ...source, sourceId: "missing-connection", connectionId: "missing" },
        { ...source, sourceId: "wrong-type", connectionId: "wrong-type" },
        { ...source, sourceId: "unconfigured", state: "declared", originClass: "plugin_facet", connectionId: null, connectionTypeId: "unconfigured" },
      ],
      returnedCount: 9,
    });
    button(host, "Refresh connections").click();
    await vi.waitFor(() => expect(button(host, "Refresh connections").disabled).toBe(false));
    expect(connectionRows(host).map(row => row.dataset.sourceId)).toEqual([
      SOURCE, "declared",
    ]);
    chooseConnection(host, "declared");
    expect(connectionRows(host).filter(row => row.dataset.sourceId === "declared").map(row => row.dataset.connectionId)).toEqual([CONNECTION]);
    expect(button(host, "Load tools").disabled).toBe(false);
  });

  test.each(["disabled connection", "deleted connection", "disabled source", "deleted source"])(
    "clears an MCP selection when refresh reveals a %s",
    async (unavailable) => {
      const { host, remote, connections } = fixture();
      await chooseComposition(host);
      await vi.waitFor(() => expect(connectionRows(host).length).toBe(1));
      chooseConnection(host);
      await loadConnection(host);
      if (unavailable.endsWith("connection")) {
        const page = await connections.listConnections();
        connections.listConnections.mockResolvedValue({
          connections: page.connections.map((connection: object) => ({
            ...connection, status: unavailable.split(" ")[0],
          })),
        });
      } else {
        const page = await remote.listRemoteSources();
        remote.listRemoteSources.mockResolvedValue({
          ...page,
          sources: page.sources.map((source: object) => ({
            ...source, state: unavailable.split(" ")[0],
          })),
        });
      }
      button(host, "Refresh connections").click();
      await vi.waitFor(() => expect(button(host, "Refresh connections").disabled).toBe(false));
      expect(connectionRows(host).length).toBe(0);
      expect(connectionRows(host).filter(row => row.querySelector<HTMLInputElement>('input[type="checkbox"]')?.checked)).toHaveLength(0);
      expect(select(host, "Connection account")).toBeNull();
      expect(button(host, "Load tools").disabled).toBe(true);
    },
  );

  test("uses the selected connection's OAuth status in its separate setup dialog", async () => {
    const { host, connections, remote } = fixture(undefined, true);
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
    await chooseComposition(host);
    await vi.waitFor(() => expect(connectionRows(host).length).toBe(1));
    chooseConnection(host);
    button(host, "Set up Fixture MCP · Fixture connection").click();
    await vi.waitFor(() => expect(connections.inspectOAuthAuthorization).toHaveBeenCalledWith(
      expect.objectContaining({ connectionId: CONNECTION }),
    ));
    await vi.waitFor(() => expect(document.querySelector<HTMLElement>('[aria-label="Tools step"]')?.hidden).toBe(false));
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("keeps batch discovery on the explicitly selected connection and discards a late response after authority loss", async () => {
    const { host, remote, profiles, setServices, busy } = fixture();
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
    browseConnectedTools(host);
    await vi.waitFor(() => expect(remote.listRemoteSources).toHaveBeenCalled());
    const page = await remote.listRemoteSources.mock.results[0]!.value;
    remote.listRemoteSources.mockResolvedValue({
      ...page,
      sources: page.sources.map((item: object) => ({
        ...item,
        originClass: "plugin_facet",
        state: "declared",
        connectionId: null,
        revision: null,
      })),
    });
    await vi.waitFor(() =>
      expect(connectionRows(host).length).toBe(1),
    );
    await vi.waitFor(() => expect(button(host, "Refresh connections").disabled).toBe(false));
    button(host, "Refresh connections").click();
    await vi.waitFor(() => {
      expect(remote.listRemoteSources).toHaveBeenCalledTimes(2);
      expect(button(host, "Refresh connections").disabled).toBe(false);
    });
    chooseConnection(host);
    let resolve!: (value: unknown) => void;
    remote.discoverRemoteCatalog.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    button(host, "Load tools").click();
    await vi.waitFor(() => expect(remote.discoverRemoteCatalog).toHaveBeenCalledOnce());
    const request = remote.discoverRemoteCatalog.mock.calls[0]![0];
    expect(request).toEqual(
      expect.objectContaining({ sourceId: SOURCE, connectionId: CONNECTION }),
    );
    setServices(undefined);
    expect(request.signal.aborted).toBe(true);
    resolve({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      operationId: UUID("d"),
      status: "observed",
      dispatchStatus: "started",
      diagnosticCode: null,
      expiresAtEpochMs: Date.now() + 300_000,
      catalogAvailable: true,
      duplicate: false,
    });
    await Promise.resolve();
    await Promise.resolve();
    expect(button(host, "Load tools").disabled).toBe(true);
    expect(host.querySelector(".remote-tool-setup")).toBeNull();
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(remote.discoverRemoteCatalog).toHaveBeenCalledOnce();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("renews an expired included catalog in place and requires explicit updated definitions", async () => {
    vi.useFakeTimers();
    const { host, profiles, remote, busy } = fixture();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(connectionRows(host).length).toBe(1),
    );
    chooseConnection(host);
    await loadConnection(host);
    input(host, "Select tool Remote lookup").click();
    await vi.advanceTimersByTimeAsync(61_000);
    expect(finishButton(host).disabled).toBe(false);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();

    let resolve!: (value: unknown) => void;
    remote.discoverRemoteCatalog.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    button(host, "Load tools").click();
    await vi.waitFor(() => expect(remote.discoverRemoteCatalog).toHaveBeenCalledOnce());
    expect(remote.reviewRemoteCatalogAccess).toHaveBeenCalledOnce();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(button(host, "Cancel").disabled).toBe(true);
    expect(connectionRows(host).every(row => row.querySelector<HTMLInputElement>('input[type="checkbox"]')!.disabled)).toBe(true);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(1);
    profiles.listFunctionToolOptions.mockResolvedValueOnce({
      ...OPTIONS,
      snapshotId: UUID("e"),
      options: [
        TOOL_OPTIONS[0],
        {
          ...TOOL_OPTIONS[1],
          catalogOperationId: UUID("d"),
          bindingId: UUID("f"),
          publicDescription: "Changed tool behavior",
          reviewDigest: `sha256:${"f".repeat(64)}`,
        },
      ],
    });
    resolve({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      operationId: UUID("d"),
      status: "observed",
      dispatchStatus: "started",
      diagnosticCode: null,
      expiresAtEpochMs: Date.now() + 300_000,
      catalogAvailable: true,
      duplicate: false,
    });
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(input(host, "Select tool Remote lookup")).not.toBeNull());
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ remoteCatalogOperationIds: [UUID("d")] }),
    );
    expect(input(host, "Select tool Remote lookup").checked).toBe(false);
    expect(host.textContent).toContain("Some selected tools changed or are unavailable");
    expect(finishButton(host).disabled).toBe(true);
    input(host, "Select tool Remote lookup").click();
    finishButton(host).click();
    await vi.waitFor(() =>
      expect(profiles.createFunctionToolProfile).toHaveBeenCalledOnce(),
    );
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        snapshotId: UUID("e"),
        bindingIds: [UUID("f")],
      }),
    );
    expect(remote.discoverRemoteCatalog).toHaveBeenCalledOnce();
  });

  test("loads a connection in one action and requires explicit ordered tool selection before a mixed save", async () => {
    const { host, profiles, remote, saved } = fixture();
    expect(profileValue(select(host, "Function-tool input support"))).toBe("");
    expect(profiles.listFunctionToolCompositionOptions).not.toHaveBeenCalled();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(connectionRows(host).length).toBe(1),
    );
    expect(connectionRows(host).filter(row => row.querySelector<HTMLInputElement>('input[type="checkbox"]')?.checked)).toHaveLength(0);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    chooseConnection(host);
    await loadConnection(host);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledWith(
      expect.objectContaining({ remoteCatalogOperationIds: [UUID("9")] }),
    );
    expect(input(host, "Select tool Read notes").checked).toBe(false);
    expect(input(host, "Select tool Remote lookup").checked).toBe(false);
    expect(host.querySelector("script")).toBeNull();
    expect(host.textContent).toContain("Fixture MCP · Fixture connection");
    expect(host.querySelector('table[aria-label="Available tools"]')).not.toBeNull();
    expect(host.textContent).not.toContain("<script>untrusted description</script>");
    button(host, "Details for Read notes").click();
    expect(host.textContent).toContain(
      "fixture.notes.default · fixture.notes.read.selected",
    );
    button(host, "Details for Remote lookup").click();
    expect(host.textContent).toContain(
      "Server-provided description: <script>untrusted description</script>",
    );
    input(host, "Select tool Remote lookup").click();
    input(host, "Select tool Read notes").click();
    button(host, "Move Read notes up").click();
    finishButton(host).click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({ ...DRAFT, ...COMPACTION_SELECTION }),
    );
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.saveRemoteClientSelection).not.toHaveBeenCalled();
  });

  test("validates an explicit empty tool set with a fresh options snapshot when saving", async () => {
    const { host, profiles } = fixture();
    await chooseComposition(host);
    expect(finishButton(host).disabled).toBe(false);
    finishButton(host).click();
    await vi.waitFor(() =>
      expect(profiles.createFunctionToolProfile).toHaveBeenCalledOnce(),
    );
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        bindingIds: [],
        snapshotId: OPTIONS.snapshotId,
      }),
    );
  });

  test("updates a saved profile to recommended inputs only after explicit selection and save", async () => {
    const preset = fixtureProfile({ executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS, functionToolBindings: [] });
    const { host, profiles } = fixture(preset);
    await vi.waitFor(() => expect(profileOptions(select(host, "Agent provider")).length).toBe(1));
    expect(profileValue(select(host, "Function-tool input support"))).toBe(OPTIONAL_CONTEXT_FUNCTION_TOOLS);
    change(select(host, "Function-tool input support"), INSTRUCTION_CONTEXT_FUNCTION_TOOLS);
    await vi.waitFor(() => expect(profiles.listFunctionToolCompositionOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ executionProfile: INSTRUCTION_CONTEXT_FUNCTION_TOOLS }),
    ));
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(select(host, "Function-tool input support").closest(".br-field")?.textContent).toContain("Review this profile’s permissions after saving.");
    await loadTools(host);
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ executionProfile: INSTRUCTION_CONTEXT_FUNCTION_TOOLS }),
    );
    expect(finishButton(host).disabled).toBe(false);
    const inputRow = [...host.querySelectorAll("tr")].find(row => row.querySelector("th")?.textContent === "Input");
    expect(inputRow?.querySelector("td")?.textContent).toBe("Text and files · separate agent instructions");
    finishButton(host).click();
    await vi.waitFor(() => expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({
      presetId: preset.presetId, expectedRevision: preset.revision,
      executionProfile: INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
    }));
  });

  test.each([TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, INSTRUCTION_CONTEXT_FUNCTION_TOOLS] as const)(
    "preserves saved selections and explicitly saves the complete replacement for %s", async (executionProfile) => {
    const preset = fixtureProfile({
      executionProfile,
      functionToolBindings: TOOL_OPTIONS.map((item, index) => ({
        ...item,
        catalogOperationId: null,
        connectionId: null,
        bindingId: UUID(index ? "b" : "a"),
        ordinal: index + 1,
      })),
      imageGenerationProviderId: "fixture.image.default",
      imageGenerationProviderPluginId: "fixture.image",
      imageGenerationModelId: "fixture.image.model",
    });
    const { host, profiles } = fixture(preset);
    await vi.waitFor(() =>
      expect(profileOptions(select(host, "Agent provider")).length).toBe(1),
    );
    const expectedProfile = executionProfile;
    expect(profileValue(select(host, "Function-tool input support"))).toBe(expectedProfile);
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    await loadTools(host);
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ executionProfile: expectedProfile }));
    expect(finishButton(host).disabled).toBe(false);
    expect(input(host, "Select tool Read notes").checked).toBe(true);
    button(host, "Remove tool Remote lookup").click();
    button(host, "Remove tool Read notes").click();
    input(host, "Select tool Read notes").click();
    finishButton(host).click();
    await vi.waitFor(() =>
      expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce(),
    );
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        executionProfile: expectedProfile,
        snapshotId: OPTIONS.snapshotId,
        presetId: preset.presetId,
        expectedRevision: REVISION,
        bindingIds: [TOOL_OPTIONS[0]!.bindingId],
        imageGenerationProviderId: "fixture.image.default",
        imageGenerationProviderPluginId: "fixture.image",
        imageGenerationModelId: "fixture.image.model",
      }),
    );
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("rejects options from an unincluded connection even when their catalog operation ID matches", async () => {
    const { host, profiles, remote } = fixture();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(connectionRows(host).length).toBe(1),
    );
    chooseConnection(host);
    profiles.listFunctionToolOptions.mockResolvedValueOnce({
      ...OPTIONS,
      options: [
        { ...TOOL_OPTIONS[1]!, connectionId: `conn_${"c".repeat(32)}` },
      ],
    });
    button(host, "Load tools").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Branespace couldn’t check your selected tools"),
    );
    expect(input(host, "Select tool Remote lookup")).toBeNull();
    expect(finishButton(host).disabled).toBe(true);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a model-contract change fences a late choices response and never selects its only provider", async () => {
    const { host, profiles } = fixture();
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    let resolve!: (value: unknown) => void;
    profiles.listFunctionToolCompositionOptions.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    change(select(host, "Function-tool input support"), TEXT_FUNCTION_TOOLS);
    profiles.listFunctionToolCompositionOptions.mockResolvedValueOnce({
      ...CHOICES,
      executionProfile: INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
      agentOptions: [],
      modelOptions: [],
    });
    change(
      select(host, "Function-tool input support"),
      INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
    );
    await vi.waitFor(() =>
      expect(profiles.listFunctionToolCompositionOptions).toHaveBeenCalledTimes(
        2,
      ),
    );
    resolve(CHOICES);
    await Promise.resolve();
    await Promise.resolve();
    expect(profileOptions(select(host, "Agent provider")).length).toBe(0);
    expect(profileValue(select(host, "Agent provider"))).toBe("");
    expect(finishButton(host).disabled).toBe(true);
  });

  test.each(["unchanged", "changed", "missing", "read failure"] as const)(
    "an expired editor validates on Finish and handles %s tools without losing intent or repeating a write",
    async (state) => {
      vi.useFakeTimers();
      const { host, profiles } = fixture();
      await chooseComposition(host);
      await loadTools(host);
      input(host, "Select tool Read notes").click();
      expect(finishButton(host).disabled).toBe(false);
      const reads = profiles.listFunctionToolOptions.mock.calls.length;
      await vi.advanceTimersByTimeAsync(61_000);
      expect(host.textContent).not.toContain("Tool options expired");
      expect(input(host, "Select tool Read notes").checked).toBe(true);
      expect(input(host, "Select tool Read notes").disabled).toBe(false);
      expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads);
      const freshTool = { ...TOOL_OPTIONS[0]!, bindingId: UUID("e"),
        ...(state === "changed" ? { reviewDigest: `sha256:${"f".repeat(64)}`, publicDescription: "Changed tool definition" } : {}) };
      if (state === "read failure") profiles.listFunctionToolOptions.mockRejectedValueOnce(new Error("Unavailable"));
      else profiles.listFunctionToolOptions.mockResolvedValueOnce({ ...OPTIONS, snapshotId: UUID("d"), options: state === "missing" ? [] : [freshTool] });
      finishButton(host).click();
      await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
      expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads + 1);
      if (state === "unchanged") {
        expect(profiles.createFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ snapshotId: UUID("d"), bindingIds: [UUID("e")] }));
      } else {
        expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
        expect(host.textContent).toContain("1 selected");
        expect(host.textContent).toContain(state === "read failure" ? "Branespace couldn’t check your selected tools" : "Some tools changed or are unavailable");
      }
    },
  );

  test.each(["unchanged", "empty"] as const)("saved connection tools are unverified until their catalog is loaded, then reconcile an %s list", async (state) => {
    const definitions = ["docs", "execute", "search"].map((name, index) => ({
      ...TOOL_OPTIONS[1]!, remoteToolId: name, publicName: name,
      selectionKey: `sha256:${String(index + 1).repeat(64)}`, bindingId: UUID(String(index + 1)),
    }));
    const original = fixtureProfile({ functionToolBindings: definitions.map((item, index) => ({
      ...item, catalogOperationId: null, ordinal: index + 1,
    })) });
    const { host, profiles, remote } = fixture(original);
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION,
      operation: { sourceId: SOURCE, connectionId: CONNECTION, operationId: UUID("9"), status: "observed",
        dispatchStatus: "started", diagnosticCode: null, expiresAtEpochMs: Date.now() - 1,
        catalogAvailable: false, duplicate: false } });
    profiles.listFunctionToolOptions.mockImplementation(async (query) => ({ ...OPTIONS,
      presetId: original.presetId, presetRevision: original.revision,
      options: query.remoteCatalogOperationIds?.length && state === "unchanged" ? definitions : [],
    }));
    await vi.waitFor(() => expect(profiles.listFunctionToolOptions).toHaveBeenCalled());
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    expect(host.textContent).toContain("3 selected");
    expect(host.textContent).not.toContain("0 available");
    expect(host.textContent).not.toContain("No compatible tools");
    expect(host.textContent).not.toContain("continue without tools");
    expect(host.textContent).not.toContain("changed or are unavailable");
    expect(host.textContent).not.toContain("Needs review");
    expect(host.textContent).toContain("Load their connection tools above to check current availability");
    const savedRows = [...host.querySelectorAll(".function-tool-selected li")];
    expect(savedRows).toHaveLength(3);
    savedRows.forEach((row) => expect(row.textContent).toContain("Fixture MCP · Fixture connection · Not checked yet"));
    expect(finishButton(host).disabled).toBe(true);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();

    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION,
      operation: { sourceId: SOURCE, connectionId: CONNECTION, operationId: UUID("9"), status: "observed",
        dispatchStatus: "started", diagnosticCode: null, expiresAtEpochMs: Date.now() + 60_000,
        catalogAvailable: true, duplicate: false } });
    chooseConnection(host);
    button(host, "Load tools").click();
    await vi.waitFor(() => expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ remoteCatalogOperationIds: [UUID("9")] })));
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    expect(host.querySelectorAll(".function-tool-selected li")).toHaveLength(3);
    expect(host.textContent).not.toContain("Not checked yet");
    if (state === "unchanged") {
      expect(host.textContent).toContain("3 selected · 3 available");
      expect(input(host, "Select all shown tools").checked).toBe(true);
      expect(finishButton(host).disabled).toBe(false);
    } else {
      expect(host.textContent).toContain("3 selected · 0 available");
      expect(host.textContent).toContain("No compatible tools were found in the loaded tool lists");
      expect(host.textContent).toContain("Some selected tools changed or are unavailable");
      expect(host.textContent).not.toContain("continue without tools");
      expect(finishButton(host).disabled).toBe(true);
    }
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("reopens three saved MCP tools, keeps select-all and refresh at three, and saves fresh bindings once", async () => {
    vi.useFakeTimers();
    const definitions = ["docs", "execute", "search"].map((name, index) => ({
      ...TOOL_OPTIONS[1]!, remoteToolId: name, publicName: name,
      selectionKey: `sha256:${String(index + 1).repeat(64)}`, bindingId: UUID(String(index + 1)),
    }));
    const original = fixtureProfile({ functionToolBindings: definitions.map((item, index) => ({
      ...item, connectionId: null, catalogOperationId: null, ordinal: index + 1,
    })) });
    const context = fixture(original);
    let latest = definitions;
    let reads = 0;
    context.profiles.listFunctionToolOptions.mockImplementation(async () => {
      reads += 1;
      latest = definitions.map((item, index) => ({ ...item, bindingId: UUID(String(reads * 3 + index)) }));
      return { ...OPTIONS, snapshotId: UUID(String(reads)), presetId: original.presetId, presetRevision: original.revision, options: latest };
    });
    context.profiles.replaceFunctionToolProfile.mockImplementation(async () => ({ changed: true,
      preset: { ...original, revision: `rev_${"c".repeat(32)}`, functionToolBindings: latest.map((item, index) => ({
        ...item, connectionId: null, catalogOperationId: null, ordinal: index + 1,
      })) },
    }));
    await vi.waitFor(() => expect(context.host.textContent).toContain("3 selected · 3 available"));
    await vi.waitFor(() => expect(button(context.host, "Go to profile step").disabled).toBe(false));
    expect(input(context.host, "Select all shown tools").checked).toBe(true);
    input(context.host, "Select all shown tools").click();
    expect(context.host.textContent).toContain("0 selected · 3 available");
    input(context.host, "Select all shown tools").click();
    expect(context.host.textContent).toContain("3 selected · 3 available");
    button(context.host, "Refresh tools").click();
    await vi.waitFor(() => expect(button(context.host, "Go to profile step").disabled).toBe(false));
    expect(context.host.querySelectorAll(".function-tool-selected li")).toHaveLength(3);
    expect(input(context.host, "Select all shown tools").checked).toBe(true);
    await vi.advanceTimersByTimeAsync(61_000);
    finishButton(context.host).click();
    await vi.waitFor(() => expect(context.saved).toHaveBeenCalledOnce());
    expect(context.profiles.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: original.presetId, expectedRevision: original.revision, snapshotId: UUID(String(reads)), bindingIds: latest.map((item) => item.bindingId),
    }));
    expect(context.profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(context.remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(context.remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    disposers.pop()!(); context.host.remove();
    const reopened = fixture(context.saved.mock.calls[0]![0]);
    reopened.profiles.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, options: latest });
    await vi.waitFor(() => expect(reopened.host.textContent).toContain("3 selected · 3 available"));
    expect(input(reopened.host, "Select all shown tools").checked).toBe(true);
    expect(reopened.host.querySelectorAll(".function-tool-selected li")).toHaveLength(3);
    expect(reopened.host.textContent).not.toContain("Needs review");
  });

  test("clearing saved MCP tools can save an empty set after the old catalog expires", async () => {
    vi.useFakeTimers();
    const { host, profiles } = fixture(fixtureProfile());
    await vi.waitFor(() => expect(host.textContent).toContain("2 selected · 2 available"));
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    input(host, "Select all shown tools").click();
    expect(host.textContent).toContain("0 selected · 2 available");
    await vi.advanceTimersByTimeAsync(61_000);
    profiles.listFunctionToolOptions.mockImplementation(async (query) => {
      if (query.remoteCatalogOperationIds?.length) throw new Error("Old catalog expired");
      return { ...OPTIONS, snapshotId: UUID("e"), options: [TOOL_OPTIONS[0]] };
    });
    finishButton(host).click();
    await vi.waitFor(() => expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ remoteCatalogOperationIds: [] }));
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({ snapshotId: UUID("e"), bindingIds: [] }));
  });

  test("clearing selected tools recovers from a failed refresh and validates an empty set before saving", async () => {
    const { host, profiles } = fixture(fixtureProfile());
    await vi.waitFor(() => expect(host.textContent).toContain("2 selected · 2 available"));
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    profiles.listFunctionToolOptions.mockImplementation(async (query) => {
      if (query.remoteCatalogOperationIds?.length) throw new Error("Old catalog expired");
      return { ...OPTIONS, snapshotId: UUID("e"), options: [TOOL_OPTIONS[0]] };
    });
    button(host, "Refresh tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Branespace couldn’t check your selected tools"));
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    input(host, "Select all shown tools").click();
    expect(host.textContent).toContain("0 selected · 2 available");
    const finish = finishButton(host);
    expect(finish.disabled).toBe(false);
    finish.click();
    await vi.waitFor(() => expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ remoteCatalogOperationIds: [] }));
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({ snapshotId: UUID("e"), bindingIds: [] }));
    expect(host.textContent).not.toContain("Branespace couldn’t check your selected tools");
  });

  test("a timed-out connection read stays distinct from an empty connection list and can be retried", async () => {
    vi.useFakeTimers();
    const { host, remote, profiles, connections } = fixture();
    browseConnectedTools(host);
    await vi.waitFor(() => expect(button(host, "Refresh connections").disabled).toBe(false));
    connections.listConnections.mockResolvedValueOnce({ connections: [] });
    button(host, "Refresh connections").click();
    await vi.waitFor(() => expect(host.textContent).toContain("No active MCP connections"));
    remote.listRemoteSources.mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
      signal!.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
    }));
    button(host, "Refresh connections").click();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(host.textContent).toContain("took too long to load your connections");
    expect(host.textContent).not.toContain("No active MCP connections");
    expect(button(host, "Refresh connections").disabled).toBe(false);
    button(host, "Refresh connections").click();
    await vi.waitFor(() => expect(host.textContent).not.toContain("took too long"));
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("a timed-out saved tool list does not open a new sign-in or remove selected tools", async () => {
    vi.useFakeTimers();
    const { host, remote, profiles } = fixture(fixtureProfile(), true);
    await vi.waitFor(() => expect(host.textContent).toContain("2 selected · 2 available"));
    await vi.waitFor(() => expect(button(host, "Load tools").disabled).toBe(false));
    remote.inspectLatestRemoteCatalog.mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
      signal!.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
    }));
    button(host, "Load tools").click();
    await vi.advanceTimersByTimeAsync(8_000);
    expect(host.textContent).toContain("Tools could not be loaded");
    expect(host.textContent).toContain("2 selected");
    expect(document.querySelector('[aria-label="OAuth sign-in"]')).toBeNull();
    expect(button(host, "Load tools").disabled).toBe(false);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test.each(["expired", "timeout", "late"] as const)("a failed %s tool check on Review preserves choices and offers direct recovery", async (failure) => {
    vi.useFakeTimers();
    const { host, profiles, remote } = fixture(fixtureProfile());
    await vi.waitFor(() => expect(host.textContent).toContain("2 selected · 2 available"));
    await vi.waitFor(() => expect(button(host, "Go to profile step").disabled).toBe(false));
    await vi.advanceTimersByTimeAsync(61_000);
    if (failure === "expired") profiles.listFunctionToolOptions.mockRejectedValueOnce(new FunctionToolOptionsReadError("connections_changed"));
    else profiles.listFunctionToolOptions.mockImplementationOnce(({ signal }) => new Promise((resolve, reject) => {
      signal!.addEventListener("abort", () => failure === "late" ? resolve(OPTIONS) : reject(new Error("aborted")), { once: true });
    }));
    finishButton(host).click();
    if (failure !== "expired") await vi.advanceTimersByTimeAsync(8_000);
    await vi.waitFor(() => expect(button(host, "Retry tool check").disabled).toBe(false));
    expect(host.textContent).toContain(failure === "expired" ? "tool list has expired or changed" : "took too long");
    expect(host.textContent).toContain("2 selected");
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(button(host, "Finish").disabled).toBe(true);
    const reads = profiles.listFunctionToolOptions.mock.calls.length;
    await vi.advanceTimersByTimeAsync(9_000);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads);
    button(host, "Review tools and connections").click();
    expect(host.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Tools & connections");
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads);
    button(host, "Retry tool check").click();
    await vi.waitFor(() => expect(host.textContent).not.toContain("Retry tool check"));
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads + 1);
    expect(host.textContent).toContain("2 selected · 2 available");
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
  });

  test("an unknown save requires inspecting saved profiles and never repeats the create", async () => {
    const { host, profiles, inspect } = fixture();
    profiles.createFunctionToolProfile.mockRejectedValueOnce(
      new FunctionToolProfileMutationError("outcome_unknown"),
    );
    await chooseComposition(host);
    await loadTools(host);
    finishButton(host).click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Core may have saved"),
    );
    expect(finishButton(host).disabled).toBe(true);
    finishButton(host).click();
    button(host, "Inspect saved profiles").click();
    expect(inspect).toHaveBeenCalledOnce();
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledTimes(1);
  });

  test("authority loss during a save aborts its request and discards the late response", async () => {
    const { host, profiles, saved, setServices } = fixture();
    let resolve!: (value: unknown) => void;
    profiles.createFunctionToolProfile.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    await chooseComposition(host);
    await loadTools(host);
    finishButton(host).click();
    await vi.waitFor(() =>
      expect(profiles.createFunctionToolProfile).toHaveBeenCalledOnce(),
    );
    const signal = profiles.createFunctionToolProfile.mock.calls[0]![0].signal;
    setServices(undefined);
    expect(signal?.aborted).toBe(true);
    resolve({ preset: fixtureProfile(), changed: true });
    await Promise.resolve();
    await Promise.resolve();
    expect(saved).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Core may have saved");
    expect(finishButton(host).disabled).toBe(true);
  });
});
