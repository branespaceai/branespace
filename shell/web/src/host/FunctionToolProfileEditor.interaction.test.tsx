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
} from "../../test-support/functionTools";
import type { ConnectionOperations } from "../contracts/connections";
import {
  CONTEXTUAL_FUNCTION_TOOLS,
  TEXT_FUNCTION_TOOLS,
  FunctionToolProfileMutationError,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
} from "../contracts/functionTools";
import type { RemoteToolOperations } from "../contracts/remoteTools";
import { FunctionToolProfileEditor } from "./FunctionToolProfileEditor";
import {
  FunctionToolSelectionFields,
  type SelectedFunctionTool,
} from "./FunctionToolSelectionFields";
import type { FunctionToolProfileServices } from "./functionToolProfilesController";

const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function fixture(preset?: FunctionToolProfile) {
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(),
    listFunctionToolProfiles: vi.fn(),
    inspectFunctionToolProfile: vi.fn(),
    deleteFunctionToolProfile: vi.fn(),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi.fn().mockImplementation(async (query) => ({
      ...OPTIONS,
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
          authenticationClass: "none",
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
    discoverRemoteCatalog: vi.fn(),
    authorizeRemoteCatalog: vi.fn(),
    saveRemoteClientSelection: vi.fn(),
  };
  const connections = {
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
    inspect = vi.fn();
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
    saved,
    inspect,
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
function change(element: HTMLSelectElement | HTMLInputElement, value: string) {
  element.value = value;
  element.dispatchEvent(
    new Event(element.tagName === "INPUT" ? "input" : "change", {
      bubbles: true,
    }),
  );
}
async function chooseComposition(host: HTMLElement) {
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
async function loadTools(host: HTMLElement) {
  button(host, "Load current tool options").click();
  await vi.waitFor(() =>
    expect(input(host, "Select tool Read notes")).not.toBeNull(),
  );
}

describe("function-tool Profile editor", () => {
  test("requires explicit composition, catalog inclusion and ordered tool selection before a mixed save", async () => {
    const { host, profiles, remote, saved } = fixture();
    expect(select(host, "Function-tool input support").value).toBe("");
    expect(profiles.listFunctionToolCompositionOptions).not.toHaveBeenCalled();
    await chooseComposition(host);
    await vi.waitFor(() =>
      expect(select(host, "MCP catalog source").options.length).toBe(2),
    );
    expect(select(host, "MCP catalog source").value).toBe("");
    expect(remote.inspectLatestRemoteCatalog).not.toHaveBeenCalled();
    change(select(host, "MCP catalog source"), SOURCE);
    button(host, "Inspect saved catalog").click();
    await vi.waitFor(() =>
      expect(button(host, "Include catalog").disabled).toBe(false),
    );
    button(host, "Include catalog").click();
    expect(profiles.listFunctionToolOptions).not.toHaveBeenCalled();
    await loadTools(host);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledWith(
      expect.objectContaining({ remoteCatalogOperationIds: [UUID("9")] }),
    );
    expect(input(host, "Select tool Read notes").checked).toBe(false);
    expect(input(host, "Select tool Remote lookup").checked).toBe(false);
    expect(host.querySelector("script")).toBeNull();
    expect(host.textContent).toContain(
      "MCP source · Fixture MCP · Fixture connection",
    );
    expect(host.textContent).toContain(
      "fixture.notes.default · fixture.notes.read.selected",
    );
    expect(host.textContent).toContain(
      "Server-provided description: <script>untrusted description</script>",
    );
    input(host, "Select tool Remote lookup").click();
    input(host, "Select tool Read notes").click();
    button(host, "Move Read notes up").click();
    button(host, "Create profile").click();
    await vi.waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining(DRAFT),
    );
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.saveRemoteClientSelection).not.toHaveBeenCalled();
  });

  test("allows an explicit empty tool set but still requires a fresh options snapshot", async () => {
    const { host, profiles } = fixture();
    await chooseComposition(host);
    expect(button(host, "Create profile").disabled).toBe(true);
    await loadTools(host);
    expect(button(host, "Create profile").disabled).toBe(false);
    button(host, "Create profile").click();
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

  test("preserves saved selections visibly until explicitly removed and saves the complete replacement", async () => {
    const preset = fixtureProfile({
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
    expect(host.textContent).toContain("Saved selection needs review");
    await loadTools(host);
    expect(button(host, "Save profile changes").disabled).toBe(true);
    expect(input(host, "Select tool Read notes").checked).toBe(false);
    button(host, "Remove tool Remote lookup").click();
    button(host, "Remove tool Read notes").click();
    input(host, "Select tool Read notes").click();
    button(host, "Save profile changes").click();
    await vi.waitFor(() =>
      expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledOnce(),
    );
    expect(profiles.replaceFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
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
        projectionId: "fixture.notes.read.recent",
      },
      TOOL_OPTIONS[1]!,
      {
        ...TOOL_OPTIONS[1]!,
        bindingId: UUID("b"),
        connectionId: secondConnection,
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
      ...host.querySelectorAll<HTMLInputElement>("input[type=checkbox]"),
    ];
    expect(
      new Set(checkboxes.map((item) => item.getAttribute("aria-label"))).size,
    ).toBe(4);
    expect(host.querySelectorAll(".function-tool-source-group")).toHaveLength(
      3,
    );
    expect(host.textContent).toContain("fixture.notes.read.recent");
    expect(host.textContent).toContain("MCP source · Fixture MCP · Work");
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
      expect(select(host, "MCP catalog source").options.length).toBe(2),
    );
    change(select(host, "MCP catalog source"), SOURCE);
    button(host, "Inspect saved catalog").click();
    await vi.waitFor(() =>
      expect(button(host, "Include catalog").disabled).toBe(false),
    );
    button(host, "Include catalog").click();
    profiles.listFunctionToolOptions.mockResolvedValueOnce({
      ...OPTIONS,
      options: [
        { ...TOOL_OPTIONS[1]!, connectionId: `conn_${"c".repeat(32)}` },
      ],
    });
    button(host, "Load current tool options").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Tool options are unavailable"),
    );
    expect(input(host, "Select tool Remote lookup")).toBeNull();
    expect(button(host, "Create profile").disabled).toBe(true);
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
      executionProfile: CONTEXTUAL_FUNCTION_TOOLS,
      agentOptions: [],
      modelOptions: [],
    });
    change(
      select(host, "Function-tool input support"),
      CONTEXTUAL_FUNCTION_TOOLS,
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
    expect(button(host, "Create profile").disabled).toBe(true);
  });

  test("expired snapshots retain visible choices but cannot be saved or silently renewed", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-07T00:00:00Z"));
    const { host, profiles } = fixture();
    await chooseComposition(host);
    await loadTools(host);
    input(host, "Select tool Read notes").click();
    expect(button(host, "Create profile").disabled).toBe(false);
    await vi.advanceTimersByTimeAsync(61_000);
    expect(host.textContent).toContain("Tool options expired");
    expect(button(host, "Create profile").disabled).toBe(true);
    expect(input(host, "Select tool Read notes").checked).toBe(true);
    expect(profiles.listFunctionToolOptions).toHaveBeenCalledTimes(1);
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("an unknown save requires inspecting saved profiles and never repeats the create", async () => {
    const { host, profiles, inspect } = fixture();
    profiles.createFunctionToolProfile.mockRejectedValueOnce(
      new FunctionToolProfileMutationError("outcome_unknown"),
    );
    await chooseComposition(host);
    await loadTools(host);
    button(host, "Create profile").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Core may have saved"),
    );
    expect(button(host, "Create profile").disabled).toBe(true);
    button(host, "Create profile").click();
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
    button(host, "Create profile").click();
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
    expect(button(host, "Create profile").disabled).toBe(true);
  });
});
