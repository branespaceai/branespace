import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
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
import type { ConnectionOperations } from "../../../../contracts/connections/connections";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../../../../contracts/functionTools/functionTools";
import type { RemoteToolOperations } from "../../../../contracts/connections/remoteTools";
import { FunctionToolProfileEditor } from "./FunctionToolProfileEditor";
import { AgentToolsFields } from "../configuration/AgentToolsFields";
import { SystemRunProfileEditor } from "../runs/SystemRunProfileEditor";
import { createSystemProfilesController } from "../catalog/systemProfilesController";
import { agenticRuntimeOperations } from "../../../../bridge/agents/agenticClient";
import {
  FunctionToolSelectionFields,
  type SelectedFunctionTool,
} from "./FunctionToolSelectionFields";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";

vi.mock("../../../../bridge/agents/agenticClient", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>();
  return { ...actual, agenticRuntimeOperations: { ...actual.agenticRuntimeOperations, listProviders: vi.fn() } };
});

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function fixture(preset?: FunctionToolProfile, oauth = false) {
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(),
    listFunctionToolProfiles: vi.fn(),
    inspectFunctionToolProfile: vi.fn(),
    deleteFunctionToolProfile: vi.fn(),
    listFunctionToolCompositionOptions: vi.fn().mockImplementation(async (query) => ({ ...CHOICES, executionProfile: query.executionProfile })),
    listFunctionToolOptions: vi.fn().mockImplementation(async (query) => ({
      ...OPTIONS,
      modelContractId: query.executionProfile === TEXT_FUNCTION_TOOLS ? "model.infer.tools.v1"
        : query.executionProfile === CONTEXTUAL_FUNCTION_TOOLS ? "model.infer.contextual_tools.v1" : "model.infer.contextual_tools.v2",
      presetId: query.presetId ?? null,
      presetRevision: query.presetRevision ?? null,
      options: query.remoteCatalogOperationIds?.length
        ? TOOL_OPTIONS
        : [TOOL_OPTIONS[0]],
    })),
    createFunctionToolProfile: vi
      .fn()
      .mockResolvedValue({ preset: fixtureProfile(), changed: true }),
    replaceFunctionToolProfile: vi
      .fn()
      .mockResolvedValue({ preset: fixtureProfile(), changed: true }),
  } satisfies FunctionToolProfileOperations;
  const remote = {
    listRemoteSources: vi.fn().mockResolvedValue({
      sources: [
        {
          sourceId: SOURCE,
          publicName: "Fixture MCP",
          state: "active",
          originClass: "custom_brane",
          revision: 1,
          connectionId: CONNECTION,
          connectionTypeId: "fixture.mcp.public",
          endpointSettingField: "endpoint",
          authenticationClass: oauth ? "oauth_bearer" : "none",
          ownerPluginId: null,
        },
      ],
      limit: 50,
      returnedCount: 1,
      nextAfterSourceId: null,
    }),
    inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      operation: {
        sourceId: SOURCE,
        connectionId: CONNECTION,
        operationId: UUID("9"),
        status: "observed",
        dispatchStatus: "started",
        diagnosticCode: null,
        expiresAtEpochMs: Date.now() + 60_000,
        catalogAvailable: true,
        duplicate: false,
      },
    }),
    inspectRemoteClientSelection: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      selectionId: UUID("a"),
      state: "selected",
      revision: 1,
      clientId: "fixture.gateway",
      providerPluginId: "fixture.provider",
    }),
    listRemoteClientOptions: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      snapshotId: UUID("b"),
      sourcePublicName: "Fixture MCP",
      authenticationClass: "none",
      options: [],
      selectionRevision: 1,
      expiresInSeconds: 60,
    }),
    reviewRemoteCatalogAccess: vi.fn().mockResolvedValue({
      sourceId: SOURCE,
      connectionId: CONNECTION,
      requirementId: UUID("c"),
      clientId: "fixture.gateway",
      endpoint: "https://mcp.example/tools",
      authenticationClass: "none",
      selectionRevision: 1,
      grantRevision: 1,
      grantStatus: "active",
      callerPluginId: "ai.branespace.core.remote_tool_catalog_caller",
      capabilityName: "mcp.catalog.read",
      riskClass: "high",
      authorityScopeDigest: `sha256:${"a".repeat(64)}`,
      providerId: "fixture.catalog",
      providerPluginId: "fixture.provider",
      networkPolicyClass: "remote_mcp_strict",
      dataEgressClass: "external_provider",
      expiresInSeconds: 60,
    }),
    discoverRemoteCatalog: vi.fn(),
    authorizeRemoteCatalog: vi.fn(),
    saveRemoteClientSelection: vi.fn(),
  };
  const connections = {
    inspectOAuthAuthorization: vi.fn().mockResolvedValue({
      connectionId: CONNECTION, authorizationId: UUID("8"), lifecycleState: "ready",
      authorizationRevision: 1, leaseGeneration: 1, operationId: UUID("8"),
      operationStage: "settled", operationDeadlineEpochMs: null, outcome: null,
      disconnectPending: false, generation: 1, credentialRevision: 1,
      expiresAtEpochMs: Date.now() + 60_000, refreshAvailable: false,
    }),
    listConnections: vi.fn().mockResolvedValue({
      connections: [
        {
          connectionId: CONNECTION,
          displayName: "Fixture connection",
          connectionTypeId: "fixture.mcp.public",
          status: "active",
        },
      ],
    }),
  };
  const initial: FunctionToolProfileServices = {
    profiles,
    remoteTools: remote as unknown as RemoteToolOperations,
    connections: connections as unknown as ConnectionOperations,
  };
  const [services, setServices] = createSignal<
    FunctionToolProfileServices | undefined
  >(initial);
  const saved = vi.fn(),
    inspect = vi.fn(),
    busy = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <FunctionToolProfileEditor
          preset={preset}
          services={services()}
          providers={undefined}
          onSaved={saved}
          onInspectSaved={inspect}
          onBusyChange={busy}
          onCancel={vi.fn()}
        />
      ),
      host,
    ),
  );
  return {
    host,
    profiles,
    remote,
    connections,
    saved,
    inspect,
    busy,
    setServices,
    services: initial,
  };
}
function select(host: HTMLElement, label: string) {
  return host.querySelector(
    `select[aria-label="${label}"]`,
  ) as HTMLSelectElement;
}
function input(host: HTMLElement, label: string) {
  return host.querySelector(`input[aria-label="${label}"]`) as HTMLInputElement;
}
function button(host: HTMLElement, label: string) {
  const value = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label,
  );
  if (!value) throw new Error(`Button not found: ${label}`);
  return value;
}
function finishButton(host: HTMLElement) {
  button(host, "Review").click();
  return button(host, "Finish");
}
function change(element: HTMLSelectElement | HTMLInputElement, value: string) {
  element.value = value;
  element.dispatchEvent(
    new Event(element.tagName === "INPUT" ? "input" : "change", {
      bubbles: true,
    }),
  );
}
async function chooseComposition(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Purpose").disabled).toBe(false));
  change(input(host, "Profile name"), DRAFT.displayName);
  change(select(host, "Function-tool input support"), TEXT_FUNCTION_TOOLS);
  await vi.waitFor(() =>
    expect(select(host, "Agent provider").options.length).toBe(2),
  );
  expect(select(host, "Agent provider").value).toBe("");
  expect(select(host, "Function-tool model").value).toBe("");
  expect(select(host, "Function-tool computer").value).toBe("");
  change(select(host, "Agent provider"), DRAFT.agentProviderId);
  change(
    select(host, "Function-tool model"),
    JSON.stringify([DRAFT.modelProviderId, DRAFT.modelId]),
  );
  change(
    select(host, "Function-tool computer"),
    CHOICES.computerOptions[0]!.computerSelectionId,
  );
}
function toolLoadButton(host: HTMLElement) {
  return [...host.querySelectorAll<HTMLButtonElement>("button")].find((item) =>
    ["Browse installed tools", "Refresh tools"].includes(item.textContent?.trim() ?? ""))!;
}
async function loadConnection(host: HTMLElement) {
  button(host, "Load connection tools").click();
  await vi.waitFor(() => expect(input(host, "Select tool Remote lookup")).not.toBeNull());
  await vi.waitFor(() => expect(host.querySelector('.function-tool-selection')?.getAttribute("aria-busy")).toBe("false"));
}
async function loadTools(host: HTMLElement) {
  await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
  toolLoadButton(host).click();
  await vi.waitFor(() =>
    expect(input(host, "Select tool Read notes")).not.toBeNull(),
  );
  await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
}

describe("function-tool Profile editor", () => {
  test("the Agent wizard renews expired options on Finish without losing three explicit remote selections", async () => {
    vi.useFakeTimers();
    const context = fixture();
    disposers.pop()!();
    context.host.replaceChildren();
    vi.mocked(agenticRuntimeOperations.listProviders).mockResolvedValue({
      runtimeStarted: true, lifecycleError: null, activationError: null,
      agentProviders: [], modelProviders: [], embeddingProviders: [],
      memoryRecallProviders: [], memoryObserveProviders: [],
    });
    let load = 0;
    const definitions = ["docs", "execute", "search"].map((name, index) => ({
      ...TOOL_OPTIONS[1]!, remoteToolId: name, publicName: name,
      selectionKey: `sha256:${String(index + 1).repeat(64)}`,
    }));
    context.profiles.listFunctionToolOptions.mockImplementation(async () => ({
      ...OPTIONS, snapshotId: UUID(String(++load)),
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
      controller.setComputerSelectionId(CHOICES.computerOptions[0]!.computerSelectionId);
      controller.setSequentialOptions({
        hostGenerationId: CHOICES.hostGenerationId, agentProviderId: DRAFT.agentProviderId,
        modelOptions: [], memoryDisabledAvailable: true, memoryBoundOptions: [],
        computerOptions: CHOICES.computerOptions.map((item) => ({ ...item, descriptor: {} })),
      });
      return <SystemRunProfileEditor family="sequential" createMode={false} makeDefault={false}
        operationsAvailable agenticHostAvailable controller={controller} functionTools={context.services}
        onFamilyChange={vi.fn()} onMakeDefaultChange={vi.fn()} onCancel={vi.fn()} onSubmit={submit} />;
    }, context.host));
    const { host } = context;
    await vi.waitFor(() => expect(button(host, "Tools & connections").disabled).toBe(false));
    button(host, "Tools & connections").click();
    await vi.waitFor(() => expect(select(host, "MCP connection").options.length).toBe(2));
    change(select(host, "MCP connection"), SOURCE);
    button(host, "Load connection tools").click();
    await vi.waitFor(() => expect(input(host, "Select tool docs")).not.toBeNull());
    for (const name of ["docs", "execute", "search"]) input(host, `Select tool ${name}`).click();
    button(host, "Next").click();
    expect(host.querySelector('[aria-current="step"]')?.getAttribute("aria-label")).toBe("Review");
    expect(submit).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(61_000);
    expect(button(host, "Finish").disabled).toBe(false);
    button(host, "Finish").click();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledOnce());
    expect(submit).toHaveBeenCalledWith({
      executionProfile: TEXT_FUNCTION_TOOLS, snapshotId: UUID(String(load)),
      bindingIds: [0, 1, 2].map((index) => UUID(String(load * 3 + index))),
    });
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
    await vi.waitFor(() => expect(select(host, "MCP connection").options.length).toBe(2));
    change(select(host, "MCP connection"), SOURCE);
    expect(select(host, "Connection account")).toBeNull();
    await loadConnection(host);
    expect(host.textContent).toContain("0 selected · 2 available");
    expect(draft).toHaveBeenLastCalledWith(expect.objectContaining({ names: [], selection: undefined }));
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(host.querySelector('table[aria-label="Available tools"]')).not.toBeNull();
    expect(host.querySelector('.function-tool-description')).toBeNull();
    input(host, "Select tool Remote lookup").click();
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

  test("shows every returned tool while enforcing the 32-selection limit and explicit review", () => {
    const tools = Array.from({ length: 40 }, (_, index) => ({ ...TOOL_OPTIONS[0]!,
      bindingId: `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
      projectionId: `fixture.tool.${index + 1}`, selectionKey: `sha256:${String(index + 1).padStart(64, "0")}`,
      publicName: `Tool ${index + 1}`, publicDescription: "Long description ".repeat(100),
    }));
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([]);
    const [available, setAvailable] = createSignal(tools);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: available() }} catalogs={[]}
      selected={selected()} fresh={true} disabled={false} canLoad={true} loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    expect(host.querySelectorAll('tbody input[type="checkbox"]')).toHaveLength(40);
    expect(host.querySelector('.function-tool-description')).toBeNull();
    for (let index = 1; index <= 32; index++) input(host, `Select tool Tool ${index}`).click();
    expect(selected()).toHaveLength(32);
    expect(input(host, "Select tool Tool 33").disabled).toBe(true);
    input(host, "Select tool Tool 1").click();
    expect(input(host, "Select tool Tool 33").disabled).toBe(false);
    input(host, "Select tool Tool 33").click();
    expect(selected().at(-1)!.option.bindingId).toBe(tools[32]!.bindingId);
    setSelected(selected().map((item) => ({ ...item, current: false })));
    setAvailable(tools.map((item) => ({ ...item, bindingId: item.bindingId.replace(/^0/, "1") })));
    expect(input(host, "Select tool Tool 2").checked).toBe(false);
    expect(input(host, "Select tool Tool 2").disabled).toBe(false);
    input(host, "Select tool Tool 2").click();
    expect(selected()).toHaveLength(32);
    expect(selected()[0]).toEqual({ option: available()[1], current: true });
    expect(host.querySelector<HTMLDetailsElement>('.function-tool-selected-details')?.open).toBe(true);
  });

  test("an empty loaded account does not imply another saved account was checked", () => {
    const otherConnection = `conn_${"c".repeat(32)}`;
    const labels = [{ sourceId: SOURCE, connectionId: CONNECTION, label: "Work account" },
      { sourceId: SOURCE, connectionId: otherConnection, label: "Personal account" }];
    const selected = [{ option: { ...TOOL_OPTIONS[1]!, catalogOperationId: null }, current: false },
      { option: { ...TOOL_OPTIONS[1]!, connectionId: otherConnection, catalogOperationId: null,
        bindingId: UUID("e"), selectionKey: `sha256:${"e".repeat(64)}` }, current: false }];
    const changed = vi.fn();
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [] }}
      catalogs={[{ ...labels[0]!, operationId: UUID("9") }]} connectionLabels={labels}
      selected={selected} fresh disabled={false} canLoad loading={false} onLoad={vi.fn()} onChange={changed} />, host));
    const rows = [...host.querySelectorAll(".function-tool-selected li")];
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain("Work account · Needs review");
    expect(rows[1]!.textContent).toContain("Personal account · Not checked yet");
    expect(host.textContent).not.toContain("0 available");
    expect(host.textContent).not.toContain("No compatible tools");
    expect(changed).not.toHaveBeenCalled();
  });

  test.each([
    { label: "another connection", previous: { ...TOOL_OPTIONS[1]!, connectionId: `conn_${"c".repeat(32)}` } },
    { label: "a saved binding for a different account", previous: { ...TOOL_OPTIONS[1]!, connectionId: null, selectionKey: `sha256:${"a".repeat(64)}` } },
    { label: "another source", previous: { ...TOOL_OPTIONS[1]!, sourceId: UUID("a") } },
    { label: "another provider", previous: { ...TOOL_OPTIONS[1]!, providerId: "fixture.other" } },
    { label: "another remote tool with the same name", previous: { ...TOOL_OPTIONS[1]!, remoteToolId: "other" } },
    { label: "a typed tool with the same name", previous: { ...TOOL_OPTIONS[0]!, publicName: TOOL_OPTIONS[1]!.publicName } },
  ])("reviewing a current row does not replace a selection from $label", ({ previous }) => {
    const option = { ...TOOL_OPTIONS[1]!, bindingId: UUID("f") };
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([{ option: previous, current: false }]);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [option] }} catalogs={[]}
      selected={selected()} fresh disabled={false} canLoad loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option: previous, current: false }, { option, current: true }]);
  });

  test("an explicit row choice removes duplicate stale entries already left in an open draft", () => {
    const previous = TOOL_OPTIONS[1]!;
    const option = { ...previous, bindingId: UUID("f"), catalogOperationId: UUID("e") };
    const [selected, setSelected] = createSignal<readonly SelectedFunctionTool[]>([
      { option: previous, current: false },
      { option: TOOL_OPTIONS[0]!, current: true },
      { option: { ...previous, bindingId: UUID("d") }, current: false },
    ]);
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <FunctionToolSelectionFields options={{ ...OPTIONS, options: [option] }} catalogs={[]}
      selected={selected()} fresh disabled={false} canLoad loading={false}
      onLoad={vi.fn()} onChange={setSelected} />, host));
    expect(selected()).toHaveLength(3);
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option, current: true }, { option: TOOL_OPTIONS[0], current: true }]);
    input(host, "Select tool Remote lookup").click();
    expect(selected()).toEqual([{ option: TOOL_OPTIONS[0], current: true }]);
  });

  test("opens tool discovery when OAuth status arrives after the saved gateway", async () => {
    const { host, remote, connections } = fixture(undefined, true);
    const status = await connections.inspectOAuthAuthorization();
    let resolve!: (value: unknown) => void;
    connections.inspectOAuthAuthorization.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
    await chooseComposition(host);
    await vi.waitFor(() => expect(select(host, "MCP connection").options.length).toBe(2));
    change(select(host, "MCP connection"), SOURCE);
    button(host, "Load connection tools").click();
    await vi.waitFor(() => expect(remote.inspectRemoteClientSelection).toHaveBeenCalledOnce());
    await Promise.resolve(); await Promise.resolve();
    resolve(status);
    await vi.waitFor(() => expect(host.querySelector<HTMLElement>('[aria-label="Tools step"]')?.hidden).toBe(false));
    await vi.waitFor(() => expect(button(host, "Discover tools").disabled).toBe(false));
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
    expect([...select(host, "MCP connection").options].map((option) => option.value)).toEqual([
      "", SOURCE, "declared",
    ]);
    change(select(host, "MCP connection"), "declared");
    expect([...select(host, "Connection account").options].map((option) => option.value)).toEqual([
      "", CONNECTION,
    ]);
    expect(select(host, "Connection account").disabled).toBe(false);
    change(select(host, "Connection account"), CONNECTION);
    expect(button(host, "Load connection tools").disabled).toBe(false);
  });

  test.each(["disabled connection", "deleted connection", "disabled source", "deleted source"])(
    "clears an MCP selection when refresh reveals a %s",
    async (unavailable) => {
      const { host, remote, connections } = fixture();
      await chooseComposition(host);
      await vi.waitFor(() => expect(select(host, "MCP connection").options.length).toBe(2));
      change(select(host, "MCP connection"), SOURCE);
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
      expect(select(host, "MCP connection").options.length).toBe(1);
      expect(select(host, "MCP connection").value).toBe("");
      expect(select(host, "Connection account")).toBeNull();
      expect(button(host, "Load connection tools").disabled).toBe(true);
    },
  );

  test("uses the selected connection's OAuth status in embedded MCP setup", async () => {
    const { host, connections, remote } = fixture(undefined, true);
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
    await chooseComposition(host);
    await vi.waitFor(() => expect(select(host, "MCP connection").options.length).toBe(2));
    change(select(host, "MCP connection"), SOURCE);
    button(host, "Load connection tools").click();
    await vi.waitFor(() => expect(connections.inspectOAuthAuthorization).toHaveBeenCalledWith(
      expect.objectContaining({ connectionId: CONNECTION }),
    ));
    await vi.waitFor(() => expect(host.querySelector<HTMLElement>('[aria-label="Tools step"]')?.hidden).toBe(false));
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("keeps inline discovery on the explicitly selected connection and discards a late response after authority loss", async () => {
    const { host, remote, profiles, setServices, busy } = fixture();
    remote.inspectLatestRemoteCatalog.mockResolvedValue({ sourceId: SOURCE, connectionId: CONNECTION, operation: null } as never);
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
      expect(select(host, "MCP connection").options.length).toBe(2),
    );
    button(host, "Refresh connections").click();
    await vi.waitFor(() => {
      expect(remote.listRemoteSources).toHaveBeenCalledTimes(2);
      expect(button(host, "Refresh connections").disabled).toBe(false);
    });
    change(select(host, "MCP connection"), SOURCE);
    expect(button(host, "Load connection tools").disabled).toBe(true);
    change(select(host, "Connection account"), CONNECTION);
    button(host, "Load connection tools").click();
    await vi.waitFor(() =>
      expect(button(host, "Discover tools").disabled).toBe(false),
    );
    expect(host.querySelectorAll('select[aria-label="MCP connection"]')).toHaveLength(1);
    expect(select(host, "Connection account").selectedOptions[0]!.textContent).toBe("Fixture connection");
    await vi.waitFor(() =>
      expect(button(host, "Discover tools").disabled).toBe(false),
    );
    let resolve!: (value: unknown) => void;
    remote.discoverRemoteCatalog.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    button(host, "Discover tools").click();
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
    expect(button(host, "Load connection tools").disabled).toBe(true);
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
      expect(select(host, "MCP connection").options.length).toBe(2),
    );
    change(select(host, "MCP connection"), SOURCE);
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
    button(host, "Load connection tools").click();
    await vi.waitFor(() =>
      expect(button(host, "Discover tools").disabled).toBe(false),
    );
    expect(remote.reviewRemoteCatalogAccess).toHaveBeenCalledOnce();
    await vi.waitFor(() =>
      expect(button(host, "Discover tools").disabled).toBe(false),
    );
    expect(host.textContent).toContain("https://mcp.example/tools");
    button(host, "Discover tools").click();
    expect(busy).toHaveBeenLastCalledWith(true);
    expect(button(host, "Cancel").disabled).toBe(true);
    expect(select(host, "MCP connection").disabled).toBe(true);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(1);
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
    await vi.waitFor(() =>
      expect(button(host, "Use these tools").disabled).toBe(false),
    );
    expect(busy).toHaveBeenLastCalledWith(false);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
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
    button(host, "Use these tools").click();
    await vi.waitFor(() => expect(input(host, "Select tool Remote lookup")).not.toBeNull());
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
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
    expect(select(host, "Function-tool input support").value).toBe("");
    expect(profiles.listFunctionToolCompositionOptions).not.toHaveBeenCalled();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(select(host, "MCP connection").options.length).toBe(2),
    );
    expect(select(host, "MCP connection").value).toBe("");
    expect(remote.inspectLatestRemoteCatalog).not.toHaveBeenCalled();
    change(select(host, "MCP connection"), SOURCE);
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
      expect.objectContaining(DRAFT),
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

  test.each([TEXT_FUNCTION_TOOLS, CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS] as const)(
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
      expect(select(host, "Agent provider").options.length).toBe(2),
    );
    const expectedProfile = executionProfile === CONTEXTUAL_FUNCTION_TOOLS ? OPTIONAL_CONTEXT_FUNCTION_TOOLS : executionProfile;
    expect(select(host, "Function-tool input support").value).toBe(expectedProfile);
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

  test("keeps same-named definitions and separate connections distinguishable without merging selections", () => {
    const secondConnection = `conn_${"c".repeat(32)}`;
    const tools = [
      TOOL_OPTIONS[0]!,
      {
        ...TOOL_OPTIONS[0]!,
        bindingId: UUID("a"),
        projectionId: "fixture.notes.read.recent", selectionKey: `sha256:${"a".repeat(64)}`,
      },
      TOOL_OPTIONS[1]!,
      {
        ...TOOL_OPTIONS[1]!,
        bindingId: UUID("b"),
        connectionId: secondConnection, selectionKey: `sha256:${"b".repeat(64)}`,
        catalogOperationId: UUID("c"),
      },
    ];
    const [selected, setSelected] = createSignal<
      readonly SelectedFunctionTool[]
    >([]);
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(
      render(
        () => (
          <FunctionToolSelectionFields
            options={{ ...OPTIONS, options: tools }}
            selected={selected()}
            fresh={true}
            disabled={false}
            canLoad={true}
            loading={false}
            onLoad={vi.fn()}
            onChange={setSelected}
            catalogs={[
              {
                operationId: UUID("9"),
                sourceId: SOURCE,
                connectionId: CONNECTION,
                label: "Fixture MCP · Personal",
              },
              {
                operationId: UUID("c"),
                sourceId: SOURCE,
                connectionId: secondConnection,
                label: "Fixture MCP · Work",
              },
            ]}
          />
        ),
        host,
      ),
    );
    const checkboxes = [
      ...host.querySelectorAll<HTMLInputElement>("tbody input[type=checkbox]"),
    ];
    expect(
      new Set(checkboxes.map((item) => item.getAttribute("aria-label"))).size,
    ).toBe(4);
    expect(host.querySelectorAll(".function-tool-source-group")).toHaveLength(
      3,
    );
    expect(host.textContent).toContain("Fixture MCP · Work");
    const details = [...host.querySelectorAll<HTMLButtonElement>('.function-tool-details-button')];
    details[1]!.click();
    expect(host.textContent).toContain("fixture.notes.read.recent");
    details[3]!.click();
    expect(host.textContent).toContain(secondConnection);
    checkboxes[1]!.click();
    checkboxes[3]!.click();
    expect(selected().map((item) => item.option.bindingId)).toEqual([
      UUID("a"),
      UUID("b"),
    ]);
    expect(checkboxes[0]!.checked).toBe(false);
    expect(checkboxes[2]!.checked).toBe(false);
  });

  test("rejects options from an unincluded connection even when their catalog operation ID matches", async () => {
    const { host, profiles, remote } = fixture();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(select(host, "MCP connection").options.length).toBe(2),
    );
    change(select(host, "MCP connection"), SOURCE);
    profiles.listFunctionToolOptions.mockResolvedValueOnce({
      ...OPTIONS,
      options: [
        { ...TOOL_OPTIONS[1]!, connectionId: `conn_${"c".repeat(32)}` },
      ],
    });
    button(host, "Load connection tools").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Tool options are unavailable"),
    );
    expect(input(host, "Select tool Remote lookup")).toBeNull();
    expect(finishButton(host).disabled).toBe(true);
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("a model-contract change fences a late choices response and never selects its only provider", async () => {
    const { host, profiles } = fixture();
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
      executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS,
      agentOptions: [],
      modelOptions: [],
    });
    change(
      select(host, "Function-tool input support"),
      OPTIONAL_CONTEXT_FUNCTION_TOOLS,
    );
    await vi.waitFor(() =>
      expect(profiles.listFunctionToolCompositionOptions).toHaveBeenCalledTimes(
        2,
      ),
    );
    resolve(CHOICES);
    await Promise.resolve();
    await Promise.resolve();
    expect(select(host, "Agent provider").options.length).toBe(1);
    expect(select(host, "Agent provider").value).toBe("");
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
      await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
      expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(reads + 1);
      if (state === "unchanged") {
        expect(profiles.createFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ snapshotId: UUID("d"), bindingIds: [UUID("e")] }));
      } else {
        expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
        expect(host.textContent).toContain("1 selected");
        expect(host.textContent).toContain(state === "read failure" ? "Tool options are unavailable" : "Some tools changed or are unavailable");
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
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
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
    change(select(host, "MCP connection"), SOURCE);
    button(host, "Load connection tools").click();
    await vi.waitFor(() => expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ remoteCatalogOperationIds: [UUID("9")] })));
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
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
    await vi.waitFor(() => expect(button(context.host, "Review").disabled).toBe(false));
    expect(input(context.host, "Select all shown tools").checked).toBe(true);
    input(context.host, "Select all shown tools").click();
    expect(context.host.textContent).toContain("0 selected · 3 available");
    input(context.host, "Select all shown tools").click();
    expect(context.host.textContent).toContain("3 selected · 3 available");
    button(context.host, "Refresh tools").click();
    await vi.waitFor(() => expect(button(context.host, "Review").disabled).toBe(false));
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
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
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
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
    profiles.listFunctionToolOptions.mockImplementation(async (query) => {
      if (query.remoteCatalogOperationIds?.length) throw new Error("Old catalog expired");
      return { ...OPTIONS, snapshotId: UUID("e"), options: [TOOL_OPTIONS[0]] };
    });
    button(host, "Refresh tools").click();
    await vi.waitFor(() => expect(host.textContent).toContain("Tool options are unavailable"));
    await vi.waitFor(() => expect(button(host, "Review").disabled).toBe(false));
    input(host, "Select all shown tools").click();
    expect(host.textContent).toContain("0 selected · 2 available");
    const finish = finishButton(host);
    expect(finish.disabled).toBe(false);
    finish.click();
    await vi.waitFor(() => expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    expect(profiles.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ remoteCatalogOperationIds: [] }));
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(expect.objectContaining({ snapshotId: UUID("e"), bindingIds: [] }));
    expect(host.textContent).not.toContain("Tool options are unavailable");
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
