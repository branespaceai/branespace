import { createRoot, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  CHOICES,
  DRAFT,
  DEPENDENCIES,
  OPTIONS,
  PRESET_ID,
  REVISION,
  TOOL_OPTIONS,
  fixtureProfile,
} from "../../test-support/functionTools";
import {
  TEXT_FUNCTION_TOOLS,
  type FunctionToolProfile,
  type FunctionToolProfileOperations,
  type FunctionToolProfilePage,
  type FunctionToolLeafDependents as DependencyPage,
} from "../contracts/functionTools";
import type { OnboardingOperations } from "../contracts/onboarding";
import { SystemProfilesPanel } from "./SystemProfilesPanel";
import { createFunctionToolProfilesController } from "./functionToolProfilesController";
import { FunctionToolLeafDependents } from "./FunctionToolLeafDependents";
import {
  GRANT_PROFILE,
  GRANT_REVIEW,
} from "../../test-support/functionToolGrants";

vi.mock("../bridge/agenticClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../bridge/agenticClient")>()),
  agenticRuntimeOperations: {
    listProviders: vi.fn().mockResolvedValue({
      runtimeStarted: true,
      lifecycleError: null,
      activationError: null,
      agentProviders: [],
      modelProviders: [],
      embeddingProviders: [],
      memoryRecallProviders: [],
      memoryObserveProviders: [],
    }),
  },
}));
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function fixture(initial: readonly FunctionToolProfile[] = []) {
  const old = {
    listCompositionPresets: vi
      .fn()
      .mockResolvedValue({ presets: [], defaultPresetId: null }),
    listSequentialCompositionPresets: vi
      .fn()
      .mockResolvedValue({ presets: [], defaultPresetId: null }),
    listEmbeddingTargetPresets: vi
      .fn()
      .mockResolvedValue({ presets: [], defaultPresetId: null }),
    createCompositionPreset: vi.fn(),
    createSequentialCompositionPreset: vi.fn(),
    replaceSequentialCompositionPreset: vi.fn(),
    setDefaultCompositionPreset: vi.fn(),
    setDefaultSequentialCompositionPreset: vi.fn(),
    clearDefaultSequentialCompositionPreset: vi.fn(),
    deleteSequentialCompositionPreset: vi.fn(),
  };
  const profiles = {
    listFunctionToolLeafDependents: vi.fn(),
    listFunctionToolProfiles: vi.fn().mockResolvedValue({
      presets: initial,
      limit: 50,
      returnedCount: initial.length,
      nextAfterPresetId: null,
    }),
    inspectFunctionToolProfile: vi.fn().mockResolvedValue(fixtureProfile()),
    createFunctionToolProfile: vi.fn().mockResolvedValue({
      preset: fixtureProfile({ functionToolBindings: [] }),
      changed: true,
    }),
    replaceFunctionToolProfile: vi.fn(),
    deleteFunctionToolProfile: vi.fn().mockResolvedValue({
      preset: fixtureProfile({
        status: "deleted",
        deletedAt: "2026-09-07T00:00:01Z",
        availabilityReason: "preset_deleted",
      }),
      changed: true,
    }),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi
      .fn()
      .mockResolvedValue({ ...OPTIONS, options: [] }),
  } satisfies FunctionToolProfileOperations;
  const grants = {
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
    inspectFunctionToolGrants: vi.fn().mockResolvedValue(GRANT_REVIEW),
    authorizeFunctionToolGrants: vi.fn(),
    revokeFunctionToolGrant: vi.fn(),
  };
  const changed = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemProfilesPanel
          profiles={undefined}
          loading={false}
          error={undefined}
          operations={old as unknown as OnboardingOperations}
          agenticHost={undefined}
          onRunProfilesChanged={changed}
          functionTools={{
            profiles,
            remoteTools: undefined,
            connections: undefined,
            grants,
          }}
        />
      ),
      host,
    ),
  );
  return { host, old, profiles, changed, grants };
}
function button(host: HTMLElement, name: string) {
  const item = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name,
  );
  if (!item) throw new Error(`Button missing: ${name}`);
  return item;
}
function change(host: HTMLElement, label: string, value: string) {
  const item = host.querySelector<HTMLInputElement | HTMLSelectElement>(
    `[aria-label="${label}"]`,
  )!;
  item.value = value;
  item.dispatchEvent(
    new Event(item.tagName === "INPUT" ? "input" : "change", { bubbles: true }),
  );
}

describe("function-tool profiles in Settings", () => {
  test("keeps saved provider selections visible after asynchronous choices arrive", async () => {
    const { host, profiles } = fixture([GRANT_PROFILE]);
    let finish!: (value: typeof CHOICES) => void;
    profiles.listFunctionToolCompositionOptions.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `Edit ${DRAFT.displayName}`).click();
    await vi.waitFor(() =>
      expect(
        profiles.listFunctionToolCompositionOptions,
      ).toHaveBeenCalledOnce(),
    );
    finish(CHOICES);
    await vi.waitFor(() => {
      const value = (label: string) =>
        host.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!
          .selectedOptions[0]!.value;
      expect(value("Agent provider")).toBe(DRAFT.agentProviderId);
      expect(value("Function-tool model")).toContain(DRAFT.modelId);
      expect(value("Function-tool computer")).toBe(
        GRANT_PROFILE.computerSelectionId,
      );
    });
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("keeps Profile details open until an in-flight permission command settles", async () => {
    const { host, grants } = fixture([GRANT_PROFILE]);
    let finish!: () => void;
    grants.authorizeFunctionToolGrants.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    button(host, "Review current permissions").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("Authorize captured permission set"),
    );
    button(host, "Authorize captured permission set").click();
    expect(button(host, "Close profile details").disabled).toBe(true);
    expect(button(host, "Done").disabled).toBe(true);
    const dialog = host.querySelector('[role="dialog"]')!;
    dialog.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    expect(host.querySelector('[role="dialog"]')).toBe(dialog);
    finish();
    await vi.waitFor(() => expect(button(host, "Done").disabled).toBe(false));
    button(host, "Done").click();
    expect(host.querySelector('[role="dialog"]')).toBeNull();
  });

  test("reads shared MCP dependencies only on request and follows a page with no matches", async () => {
    const { host, profiles } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    expect(profiles.listFunctionToolLeafDependents).not.toHaveBeenCalled();
    const after = `preset_${"4".repeat(32)}`;
    profiles.listFunctionToolLeafDependents.mockResolvedValueOnce({
      ...DEPENDENCIES,
      profiles: [],
      examinedProfileCount: 50,
      nextAfterPresetId: after,
    });
    button(host, "Show profiles sharing permission for Remote lookup").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("No matching profiles on this page"),
    );
    expect(profiles.listFunctionToolLeafDependents).toHaveBeenLastCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
        toolBindingId: TOOL_OPTIONS[1]!.bindingId,
        limit: 50,
      }),
    );
    profiles.listFunctionToolLeafDependents.mockResolvedValueOnce({
      ...DEPENDENCIES,
      profiles: [
        {
          ...DEPENDENCIES.profiles[0]!,
          presetId: `preset_${"5".repeat(32)}`,
          displayName: "<script>Shared profile</script>",
        },
      ],
    });
    button(host, "Next dependency page").click();
    await vi.waitFor(() =>
      expect(host.textContent).toContain("<script>Shared profile</script>"),
    );
    expect(host.querySelector("script")).toBeNull();
    expect(profiles.listFunctionToolLeafDependents).toHaveBeenLastCalledWith(
      expect.objectContaining({ afterPresetId: after }),
    );
    expect(host.textContent).toContain(
      "Running work and direct tool use may also depend on this permission",
    );
    expect(profiles.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(profiles.deleteFunctionToolProfile).not.toHaveBeenCalled();
  });

  test("authority loss discards a late dependency response", async () => {
    let resolve!: (value: DependencyPage) => void;
    const read = vi.fn().mockImplementation(
      () =>
        new Promise<DependencyPage>((done) => {
          resolve = done;
        }),
    );
    const [operations, setOperations] = createSignal<
      FunctionToolProfileOperations | undefined
    >({
      listFunctionToolLeafDependents: read,
    } as unknown as FunctionToolProfileOperations);
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(
      render(
        () => (
          <FunctionToolLeafDependents
            profile={fixtureProfile()}
            tool={TOOL_OPTIONS[1]!}
            operations={operations()}
          />
        ),
        host,
      ),
    );
    button(host, "Show profiles sharing permission for Remote lookup").click();
    expect(read).toHaveBeenCalledTimes(1);
    setOperations(undefined);
    resolve(DEPENDENCIES);
    await Promise.resolve();
    expect(read.mock.calls[0]![0].signal.aborted).toBe(true);
    expect(host.querySelector("section")).toBeNull();
    expect(
      button(host, "Show profiles sharing permission for Remote lookup")
        .disabled,
    ).toBe(true);
  });

  test("a late inventory read cannot hide a successful save or resurrect a deleted profile", async () => {
    let finishRead!: (page: FunctionToolProfilePage) => void;
    const list = vi.fn().mockImplementation(
      () =>
        new Promise<FunctionToolProfilePage>((resolve) => {
          finishRead = resolve;
        }),
    );
    const remove = vi.fn().mockResolvedValue({
      preset: fixtureProfile({ status: "deleted" }),
      changed: true,
    });
    const controller = createRoot((dispose) => {
      disposers.push(dispose);
      return createFunctionToolProfilesController({
        operations: {
          listFunctionToolProfiles: list,
          deleteFunctionToolProfile: remove,
        } as unknown as FunctionToolProfileOperations,
      });
    });
    await vi.waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    const preset = fixtureProfile();
    controller.saved(preset);
    finishRead({
      presets: [],
      limit: 50,
      returnedCount: 0,
      nextAfterPresetId: null,
    });
    await Promise.resolve();
    expect(controller.presets()).toEqual([preset]);
    expect(list.mock.calls[0]![0].signal.aborted).toBe(true);

    const refresh = controller.refresh();
    await controller.remove(preset);
    finishRead({
      presets: [preset],
      limit: 50,
      returnedCount: 1,
      nextAfterPresetId: null,
    });
    await refresh;
    expect(controller.presets()).toEqual([]);
    expect(list.mock.calls[1]![0].signal.aborted).toBe(true);
    expect(remove).toHaveBeenCalledTimes(1);
  });

  test("creates from the existing family dialog, updates the inventory and leaves legacy defaults untouched", async () => {
    const { host, old, profiles, changed } = fixture();
    await vi.waitFor(() =>
      expect(button(host, "Create profile").disabled).toBe(false),
    );
    button(host, "Create profile").click();
    host
      .querySelector<HTMLInputElement>('input[value="function-tools"]')!
      .click();
    expect(
      host.querySelector('[aria-label="Function-tool input support"]'),
    ).not.toBeNull();
    change(host, "Profile name", DRAFT.displayName);
    change(host, "Function-tool input support", TEXT_FUNCTION_TOOLS);
    await vi.waitFor(() =>
      expect(button(host, "Refresh compatible choices").disabled).toBe(false),
    );
    change(host, "Agent provider", DRAFT.agentProviderId);
    change(
      host,
      "Function-tool model",
      JSON.stringify([DRAFT.modelProviderId, DRAFT.modelId]),
    );
    change(
      host,
      "Function-tool computer",
      CHOICES.computerOptions[0]!.computerSelectionId,
    );
    button(host, "Load current tool options").click();
    const form = host.querySelector<HTMLElement>(".function-tool-editor")!;
    await vi.waitFor(() =>
      expect(button(form, "Create profile").disabled).toBe(false),
    );
    button(form, "Create profile").click();
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    expect(changed).toHaveBeenCalledTimes(1);
    expect(profiles.createFunctionToolProfile).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Selected per Run");
    for (const [name, call] of Object.entries(old))
      if (!name.startsWith("list")) expect(call).not.toHaveBeenCalled();
  });

  test("inspects ordered saved tools and deletes only the new family with explicit revision-fenced confirmation", async () => {
    const { host, profiles, old, changed } = fixture([fixtureProfile()]);
    await vi.waitFor(() =>
      expect(
        host.querySelector(`[data-profile-id="${PRESET_ID}"]`),
      ).not.toBeNull(),
    );
    button(host, `View details for ${DRAFT.displayName}`).click();
    expect(host.textContent).toContain("Selected tools · 2");
    expect(host.textContent).toContain(
      "Run execution is not available for this profile yet.",
    );
    button(host, "Done").click();
    button(host, `Delete ${DRAFT.displayName}`).click();
    expect(profiles.deleteFunctionToolProfile).not.toHaveBeenCalled();
    button(host, "Delete profile").click();
    await vi.waitFor(() =>
      expect(host.querySelector(`[data-profile-id="${PRESET_ID}"]`)).toBeNull(),
    );
    expect(profiles.deleteFunctionToolProfile).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        expectedRevision: REVISION,
      }),
    );
    expect(old.deleteSequentialCompositionPreset).not.toHaveBeenCalled();
    expect(changed).toHaveBeenCalledTimes(1);
  });
});
