import { DialogWindow } from "@brane-uikit";
import { createSignal, onCleanup } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { GRANT_PROFILE } from "../../../../test-support/functionToolGrants";
import { defaultSequentialCatalog } from "../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import type { RunRequestControlsSource } from "../../../contracts/agents/runRequestControls";
import type { ConnectionOperations } from "../../../contracts/connections/connections";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import type { RemoteToolOperations } from "../../../contracts/connections/remoteTools";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import type { PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { SystemSectionRequest } from "./SystemSurface";
import { SystemSurface } from "./SystemSurface";
import { SystemPluginTabs } from "./SystemTabs";
import { choosePluginOption } from "../plugins/manager/pluginManager.test.fixture";
import {
  PLUGIN_ID,
  activeDisposers,
  authorityOperations,
  blockedAuthority,
  buttonByLabel,
  clickButton,
  describedTooltip,
  fetchMock,
  jsonResponse,
  lifecycleOperations,
  onboardingOperations,
  profileCategoryTabs,
  readProjection,
  renderSystem,
  selectProfileCategory,
  settingsList,
  settingsSnapshot,
  setupSystemSurfaceFixtures,
  waitFor,
  waitForElement,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test("loads the menu inventory but defers unopened settings panels", async () => {
    const operations = onboardingOperations({});
    const inventoryChanged = vi.fn();
    const [visible, setVisible] = createSignal(false);
    const [request, setRequest] = createSignal<SystemSectionRequest>();
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      compositionPresets={operations} visible={visible()} sectionRequest={request()}
      onInventoryStateChange={inventoryChanged} />, host));
    await waitFor(() => inventoryChanged.mock.calls.some(([state]) => state.inventory && !state.loading));
    const catalogReads = () => fetchMock.mock.calls.filter(([input]) =>
      ["/api/v1/activated-plugin-contracts", "/api/v1/plugin-contracts"].includes(String(input)));
    expect(catalogReads()).toHaveLength(0);
    expect(operations.listCompositionPresets).not.toHaveBeenCalled();
    expect(operations.listSequentialCompositionPresets).not.toHaveBeenCalled();
    expect(host.querySelector("#system-panel-profiles")?.childElementCount).toBe(0);
    setRequest({ id: 1, section: "profiles" });
    await Promise.resolve();
    expect(operations.listSequentialCompositionPresets).not.toHaveBeenCalled();
    setVisible(true);
    await waitFor(() => vi.mocked(operations.listSequentialCompositionPresets).mock.calls.length > 0);
    expect(catalogReads()).toHaveLength(2);
    const content = host.querySelector("#system-panel-profiles")!.firstElementChild;
    expect(content).not.toBeNull();
    setVisible(false);
    setRequest({ id: 2, section: "health" });
    expect(host.querySelector("#system-panel-profiles")!.firstElementChild).toBe(content);
    setVisible(true);
    setRequest({ id: 3, section: "profiles" });
    expect(host.querySelector("#system-panel-profiles")!.firstElementChild).toBe(content);
  });

  test("managed settings query only while visible and never start sign-in on navigation", async () => {
    const list = vi.fn(async () => []), start = vi.fn(), complete = vi.fn();
    const selectorMount = vi.fn();
    const operations = { list, start, complete } as unknown as ManagedContextOperations;
    const [visible, setVisible] = createSignal(false);
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      managedContexts={operations} onWorkspaceSelectorMount={selectorMount} visible={visible()} sectionRequest={{ id: 1, section: "managed-hosts" }} />, host));
    await Promise.resolve(); expect(list).not.toHaveBeenCalled();
    setVisible(true); await waitFor(() => list.mock.calls.length === 1);
    expect(document.getElementById("system-panel-managed-hosts")?.hidden).toBe(false);
    expect(document.body.textContent).toContain("Personal uses your selected database");
    expect(document.body.textContent).toContain("Active workspace");
    expect(selectorMount).toHaveBeenCalledOnce();
    expect(selectorMount.mock.calls[0]![0].closest("#system-panel-managed-hosts")).not.toBeNull();
    expect(start).not.toHaveBeenCalled(); expect(complete).not.toHaveBeenCalled();
    setVisible(false); await Promise.resolve(); expect(list).toHaveBeenCalledOnce();
  });

  test.each([true, false])("separates update resume, full checks and the activated=%s plugin review", async activated => {
    fetchMock.mockImplementation(async input => {
      const path = new URL(String(input), "http://localhost").pathname;
      const body = readProjection(path, { restartPending: true });
      if (path === "/api/v1/plugins") (body as { entries: { activated: boolean }[] }).entries[0]!.activated = activated;
      return jsonResponse(body);
    });
    const [pending, setPending] = createSignal(false);
    const resume = vi.fn(), checkAll = vi.fn(), review = vi.fn();
    const operations = lifecycleOperations({});
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={operations} pluginSettings={undefined}
      pendingUpdateSetup={pending()} onResumeUpdateSetup={resume} onCheckAllSetup={checkAll}
      onReviewPluginUpdateSetup={review} />, host));
    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    expect(document.body.textContent).not.toContain("Resume update setup");
    choosePluginOption(host, "Check all setup"); expect(checkAll).toHaveBeenCalledOnce();
    setPending(true); clickButton(host, "Resume update setup"); expect(resume).toHaveBeenCalledOnce();
    buttonByLabel(document.body, "Actions and details for Example plugin").dispatchEvent(
      new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }),
    );
    await Promise.resolve();
    const item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
      .find(value => value.textContent?.trim() === "Review update setup");
    if (activated) {
      expect(item).toBeTruthy(); item!.focus();
      item!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      expect(review).toHaveBeenCalledExactlyOnceWith(PLUGIN_ID);
    } else {
      expect(item).toBeUndefined(); expect(review).not.toHaveBeenCalled();
    }
    expect(operations.activatePlugin).not.toHaveBeenCalled();
    expect(operations.installPlugin).not.toHaveBeenCalled();
  });

  test("keeps Refresh in the dialog header across closing and reopening", async () => {
    const [open, setOpen] = createSignal(true);
    const [headerMount, setHeaderMount] = createSignal<HTMLElement>();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => (
      <DialogWindow title="Branespace Settings" open={open()} keepContentMounted
        onClose={() => setOpen(false)} closeLabel="Close system settings"
        headerActions={<div ref={(element) => {
          setHeaderMount(element);
          onCleanup(() => setHeaderMount(undefined));
        }} />}>
        <SystemSurface embedded headerActionsMount={headerMount()}
          pluginLifecycle={undefined} pluginSettings={undefined} />
      </DialogWindow>
    ), host));

    await waitFor(() => !buttonByLabel(document.body, "Refresh system settings").disabled);
    const surface = document.body.querySelector(".system-surface");
    for (let opening = 0; opening < 2; opening += 1) {
      const header = document.body.querySelector<HTMLElement>(".br-dialog-window__header")!;
      const refresh = buttonByLabel(header, "Refresh system settings");
      const close = buttonByLabel(header, "Close system settings");
      expect([...header.querySelectorAll("button")]).toEqual([refresh, close]);
      expect(describedTooltip(refresh)?.textContent).toBe("Refresh settings and plugin status from Branespace");
      expect(surface?.querySelector('[aria-label="Refresh system settings"]')).toBeNull();
      expect(document.body.querySelectorAll('[aria-label="Refresh system settings"]')).toHaveLength(1);
      for (const tab of surface!.querySelectorAll<HTMLElement>(".system-tabs [role=tab]")) {
        const panel = document.getElementById(tab.getAttribute("aria-controls")!);
        expect(panel?.getAttribute("aria-labelledby")).toBe(tab.id);
      }
      const readsBeforeRefresh = fetchMock.mock.calls.length;
      refresh.click();
      expect(refresh.disabled).toBe(true);
      await waitFor(() => !refresh.disabled && fetchMock.mock.calls.length > readsBeforeRefresh);
      close.click();
      expect(document.body.querySelector(".br-dialog-window__header")).toBeNull();
      expect(document.body.querySelector(".system-surface")).toBe(surface);
      setOpen(true);
      await waitFor(() => document.body.querySelector(".br-dialog-window__header") !== null);
    }
  });

  test("uses keyboard tab navigation without a duplicate plugin settings tab", async () => {
    const { host } = renderSystem(undefined);
    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    const overview = buttonByLabel(host, "Overview");
    const health = buttonByLabel(host, "Health");
    const managed = buttonByLabel(host, "Managed Hosts");
    const press = (tab: HTMLElement, key: string) => tab.dispatchEvent(
      new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
    );

    overview.focus();
    press(overview, "ArrowRight");
    await waitFor(() => document.activeElement === health);
    expect(health.getAttribute("aria-selected")).toBe("true");
    expect(health.getAttribute("aria-controls")).toBe("system-panel-health");
    expect(document.getElementById("system-panel-health")?.getAttribute("aria-labelledby")).toBe(health.id);
    expect(document.getElementById("system-panel-overview")?.hidden).toBe(true);
    expect(document.getElementById("system-panel-health")?.hidden).toBe(false);
    expect(host.querySelectorAll('.system-tabs [tabindex="0"]')).toHaveLength(1);

    press(health, "End");
    await waitFor(() => document.activeElement === managed);
    expect(document.getElementById("system-panel-managed-hosts")?.hidden).toBe(false);
    press(managed, "Home");
    await waitFor(() => document.activeElement === overview);
    expect(document.getElementById("system-panel-managed-hosts")?.hidden).toBe(true);
    expect(document.getElementById("system-tab-settings")).toBeNull();
    expect(document.getElementById("system-panel-settings")).toBeNull();
  });

  test("opens requested plugin repair above retained Settings and refreshes its source on every reopen", async () => {
    let updatePending = false;
    fetchMock.mockImplementation(async input => jsonResponse(readProjection(String(input), {
      restartPending: true, updatePending,
    })));
    const [open, setOpen] = createSignal(false);
    const [ready, setReady] = createSignal(false);
    const [request, setRequest] = createSignal<SystemSectionRequest>();
    let requestId = 0;
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <DialogWindow title="Onboarding" onClose={vi.fn()}>
      <button onClick={() => {
        setRequest({ id: ++requestId, section: "plugins", pluginId: PLUGIN_ID });
        setOpen(true);
      }}>Review plugin</button>
      <DialogWindow title="Branespace Settings" class="system-modal" open={open()} keepContentMounted
        closeLabel="Close system settings" onOpenAutoFocus={() => setReady(true)}
        onClose={() => { setReady(false); setOpen(false); setRequest(undefined); }}>
        <SystemSurface visible={open() && ready()} sectionRequest={request()}
          pluginLifecycle={undefined} pluginSettings={undefined} />
      </DialogWindow>
    </DialogWindow>, host));
    await waitFor(() => !buttonByLabel(document.body, "Refresh system settings").disabled);
    const inventoryReads = () => fetchMock.mock.calls.filter(([input]) => String(input) === "/api/v1/plugins").length;
    for (let visit = 0; visit < 2; visit += 1) {
      updatePending = visit === 0;
      const readsBefore = inventoryReads();
      clickButton(document.body, "Review plugin");
      await vi.waitFor(() => expect(document.querySelector(".plugin-detail-dialog")?.contains(document.activeElement),
        `Visit ${visit}: active ${document.activeElement?.outerHTML.slice(0, 200)}`).toBe(true));
      await waitFor(() => inventoryReads() > readsBefore &&
        !buttonByLabel(document.body, "Refresh system settings").disabled);
      const dialog = document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
      expect(dialog.closest('[aria-hidden="true"]')).toBeNull();
      expect(dialog.textContent?.includes("Replace release")).toBe(updatePending);
      expect(dialog.textContent?.includes("1.1.0")).toBe(updatePending);
      const dialogs = [...document.querySelectorAll('[role="dialog"]')];
      expect(dialogs.indexOf(dialog)).toBeGreaterThan(dialogs.indexOf(document.querySelector(".system-modal")!));
      clickButton(dialog, "Close plugin details");
      await waitFor(() => document.querySelector(".plugin-detail-dialog") === null);
      expect(document.querySelector(".system-modal")).not.toBeNull();
      clickButton(document.body, "Close system settings");
      await waitFor(() => document.querySelector(".system-modal") === null);
    }
  });

  test("retains exact plugin details through a failed inventory refresh and locks stale actions until recovery", async () => {
    let unavailable = false;
    fetchMock.mockImplementation(async input => {
      if (unavailable && String(input) === "/api/v1/plugins") throw new TypeError("Offline");
      return jsonResponse(readProjection(String(input), { updatePending: true }));
    });
    const operations = lifecycleOperations({});
    const { host } = renderSystem(undefined, operations);
    await waitFor(() => !buttonByLabel(host, "Refresh system settings").disabled);
    clickButton(host, "Plugins");
    clickButton(host, "Open details for Example plugin");
    const dialog = document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
    expect(buttonByLabel(dialog, "Replace release").disabled).toBe(false);
    unavailable = true;
    buttonByLabel(host, "Refresh system settings").click();
    await waitFor(() => !buttonByLabel(host, "Refresh system settings").disabled);
    expect(document.querySelector(".plugin-detail-dialog")).toBe(dialog);
    expect(buttonByLabel(dialog, "Replace release").disabled).toBe(true);
    expect(dialog.querySelector('[role="alert"]')).not.toBeNull();
    unavailable = false;
    buttonByLabel(host, "Refresh system settings").click();
    await waitFor(() => !buttonByLabel(dialog, "Replace release").disabled);
    expect(document.querySelector(".plugin-detail-dialog")).toBe(dialog);
    expect(dialog.querySelector('[role="alert"]')).toBeNull();
    expect(operations.installPlugin).not.toHaveBeenCalled();
  });

  test("separates plugins and skills, preserves drafts, and reveals requested plugin details", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [request, setRequest] = createSignal<number>();
    activeDisposers.push(render(() => <SystemPluginTabs skillsAvailable detailsRequestId={request()}
      skills={<textarea aria-label="Skill draft" />}><input aria-label="Plugin search" /></SystemPluginTabs>, host));
    const plugins = buttonByLabel(host, "Plugins");
    const skills = buttonByLabel(host, "Skills");
    const pluginPanel = host.querySelector("input")!.closest<HTMLElement>('[role="tabpanel"]')!;
    const skillPanel = host.querySelector("textarea")!.closest<HTMLElement>('[role="tabpanel"]')!;
    expect(pluginPanel.hidden).toBe(false);
    expect(skillPanel.hidden).toBe(true);
    const search = host.querySelector("input")!;
    search.value = "Ollama";
    plugins.focus();
    plugins.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    await waitFor(() => skills.getAttribute("aria-selected") === "true");
    expect(pluginPanel.hidden).toBe(true);
    expect(skillPanel.hidden).toBe(false);
    const draft = host.querySelector("textarea")!;
    draft.value = "Unsaved skill instructions";
    setRequest(1);
    expect(plugins.getAttribute("aria-selected")).toBe("true");
    expect(pluginPanel.hidden).toBe(false);
    expect(host.querySelector("input")).toBe(search);
    expect(search.value).toBe("Ollama");
    skills.click();
    expect(host.querySelector("textarea")).toBe(draft);
    expect(draft.value).toBe("Unsaved skill instructions");
  });

  test("refreshes Health from the dialog header and routes its warning actions", async () => {
    let failed = true;
    fetchMock.mockImplementation(async (input) => jsonResponse(String(input) === "/api/v1/status"
      ? { healthy: !failed, checks: [{ name: "activation preflight", state: failed ? "fail" : "pass", detail: "private" }] }
      : readProjection(String(input))));
    const onOpenOperationalStatus = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      operationalIssueCount={2} onOpenOperationalStatus={onOpenOperationalStatus} />, host));
    await waitFor(() => !buttonByLabel(host, "Refresh system settings").disabled);
    clickButton(host, "Health");
    await waitFor(() => host.textContent?.includes("1 check failed."));
    clickButton(host, "Operational status (2 issues)");
    expect(onOpenOperationalStatus).toHaveBeenCalledOnce();
    clickButton(host, "Open Plugins Manager");
    const pluginsTab = host.querySelector<HTMLElement>("#system-tab-plugins");
    expect(pluginsTab?.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(pluginsTab);
    clickButton(host, "Health");
    await waitFor(() => host.textContent?.includes("1 check failed."));
    failed = false;
    buttonByLabel(host, "Refresh system settings").click();
    await waitFor(() => host.querySelector(".system-health__summary")?.textContent?.includes("Healthy"));
    expect(host.querySelector(".system-health__notice")).toBeNull();
    expect(fetchMock.mock.calls.filter(([input]) => String(input) === "/api/v1/status")).toHaveLength(3);
  });

  test("opens the identified plugin repeatedly and refreshes its diagnostics with node health", async () => {
    let failed = true;
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/v1/status") return jsonResponse({ healthy: !failed,
        checks: [{ name: "activation preflight", state: failed ? "fail" : "pass", detail: "private" }] });
      const projection = readProjection(path, { restartPending: true }) as Record<string, unknown>;
      if (path === "/api/v1/plugins/preflight" && failed) {
        projection.eligible_count = 0;
        projection.blocked_count = 1;
        const entry = (projection.entries as Record<string, unknown>[])[0]!;
        entry.preflight_state = "blocked";
        entry.blockers = [{ code: "required_capability_unavailable", detail: "Missing example dependency" }];
      }
      return jsonResponse(projection);
    });
    const [sectionRequest, setSectionRequest] = createSignal<SystemSectionRequest>({ id: 1, section: "health" });
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface sectionRequest={sectionRequest()}
      pluginLifecycle={undefined} pluginSettings={undefined} />, host));
    await waitFor(() => host.querySelector(".system-health__plugins")?.textContent?.includes("Example plugin"));
    for (let visit = 0; visit < 2; visit += 1) {
      clickButton(host, "Open Example plugin in Plugins Manager");
      await waitFor(() => document.querySelector(".plugin-detail-dialog") !== null);
      const dialog = document.querySelector<HTMLElement>(".plugin-detail-dialog")!;
      expect(document.getElementById(dialog.getAttribute("aria-labelledby")!)?.textContent).toBe("Example plugin");
      clickButton(dialog, "Technical details");
      expect(dialog.querySelector('table[aria-label="Technical details"]')?.textContent).toContain(PLUGIN_ID);
      expect(dialog.textContent).toContain("Missing example dependency");
      clickButton(document.body, "Close plugin details");
      await waitFor(() => document.querySelector(".plugin-detail-dialog") === null);
      setSectionRequest({ id: visit + 2, section: "health" });
      await waitFor(() => host.querySelector(".system-health__plugins") !== null
        && !buttonByLabel(host, "Refresh node health").disabled);
    }
    const previousPreflights = fetchMock.mock.calls.filter(([input]) => String(input) === "/api/v1/plugins/preflight").length;
    failed = false;
    clickButton(host, "Refresh node health");
    await waitFor(() => host.querySelector(".system-health__summary")?.textContent?.includes("Healthy")
      && !buttonByLabel(host, "Refresh node health").disabled);
    expect(host.querySelector(".system-health__plugins")).toBeNull();
    expect(fetchMock.mock.calls.filter(([input]) => String(input) === "/api/v1/plugins/preflight"))
      .toHaveLength(previousPreflights + 1);
  });

  test("routes a catalog blocker into the exact connection setup once without reviewing or dispatching", async () => {
    const sourceId = GRANT_PROFILE.functionToolBindings[0]!.sourceId;
    const connectionId = `conn_${"a".repeat(32)}`;
    const profiles = { inspectFunctionToolProfile: vi.fn().mockResolvedValue({ ...GRANT_PROFILE,
      functionToolBindings: GRANT_PROFILE.functionToolBindings.map(tool => ({ ...tool, connectionId })) }),
      listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: [], nextAfterPresetId: null }),
    } as unknown as FunctionToolProfileOperations;
    const connections = { listConnections: vi.fn().mockResolvedValue({ connections: [{ connectionId,
      displayName: "Exact saved account", connectionTypeId: "fixture.mcp", status: "active", settings: {}, secretRefs: {},
    }], defaults: [] }) } as unknown as ConnectionOperations;
    const remote = {
      listRemoteSources: vi.fn().mockResolvedValue({ sources: [{ sourceId, connectionId, connectionTypeId: "fixture.mcp",
        state: "active", revision: 1, authenticationClass: "none", publicName: "Exact MCP source" }], nextAfterSourceId: null }),
      inspectRemoteClientSelection: vi.fn().mockResolvedValue({ state: "unselected" }),
      listRemoteClientOptions: vi.fn().mockResolvedValue({ options: [], expiresInSeconds: 60 }),
      inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({ operation: null }),
      reviewRemoteCatalogAccess: vi.fn(), authorizeRemoteCatalog: vi.fn(), discoverRemoteCatalog: vi.fn(),
    };
    const grants = { refreshFunctionToolCatalogs: vi.fn(), inspectFunctionToolGrants: vi.fn(),
      authorizeFunctionToolGrants: vi.fn(), revokeFunctionToolGrant: vi.fn(),
      listRememberedToolConsents: vi.fn(), revokeRememberedToolConsent: vi.fn() } satisfies FunctionToolGrantOperations;
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      functionToolProfiles={profiles} functionToolGrants={grants} connections={connections}
      remoteTools={remote as unknown as RemoteToolOperations} sectionRequest={{ id: 1, section: "profiles", profileDetails: {
        presetId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision,
        computerAllowance: 3, delegationLifetimeSeconds: 420, catalogTarget: { sourceId, connectionId },
      } }} />, host));
    await waitFor(() => document.body.querySelector('[aria-label="Close connection details"]') !== null);
    expect(host.querySelector("#system-tab-connections")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Exact saved account");
    expect(remote.inspectRemoteClientSelection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ sourceId, connectionId }));
    clickButton(document.body, "Close connection details");
    buttonByLabel(host, "Profiles").click();
    await Promise.resolve();
    expect(host.querySelector("#system-tab-profiles")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(profiles.inspectFunctionToolProfile).toHaveBeenCalledOnce();
    for (const method of Object.values(grants)) expect(method).not.toHaveBeenCalled();
    expect(remote.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });

  test("routes a composer request through Profiles to exact Details without checking permissions", async () => {
    const profiles = {
      inspectFunctionToolProfile: vi.fn().mockResolvedValue(GRANT_PROFILE),
      listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: [], limit: 50, returnedCount: 0, nextAfterPresetId: null }),
      listFunctionToolLeafDependents: vi.fn(), createFunctionToolProfile: vi.fn(),
      replaceFunctionToolProfile: vi.fn(), deleteFunctionToolProfile: vi.fn(),
      listFunctionToolCompositionOptions: vi.fn(), listFunctionToolOptions: vi.fn(),
    } satisfies FunctionToolProfileOperations;
    const grants = {
      refreshFunctionToolCatalogs: vi.fn(), inspectFunctionToolGrants: vi.fn(),
      authorizeFunctionToolGrants: vi.fn(), revokeFunctionToolGrant: vi.fn(),
      listRememberedToolConsents: vi.fn(), revokeRememberedToolConsent: vi.fn(),
    } satisfies FunctionToolGrantOperations;
    const [request, setRequest] = createSignal<SystemSectionRequest>();
    const onClose = vi.fn(() => setRequest(undefined));
    const savedDefaults = { revision: 1, policyRevision: 1, selectionRevision: 1, controls: {
      computerAllowance: 3, delegationLifetimeSeconds: 420, responseOperators: null,
    } };
    const runControls = {
      getSnapshot: () => savedDefaults,
      refresh: vi.fn().mockResolvedValue(savedDefaults),
      subscribe: () => ({ dispose() {} }),
    } satisfies RunRequestControlsSource;
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined}
      pluginSettings={undefined} functionToolProfiles={profiles} functionToolGrants={grants}
      runControls={runControls}
      sectionRequest={request()} onClose={onClose} />, host));
    setRequest({ id: 1, section: "profiles", profileDetails: {
      presetId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    } });
    await waitFor(() => document.body.querySelector(".profile-details") !== null);
    expect(document.body.querySelector("#system-tab-profiles")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.textContent).toContain("Computer authority limits: 3 computer actions · delegation expires after 7 minutes.");
    expect(profiles.inspectFunctionToolProfile).toHaveBeenCalledExactlyOnceWith({
      presetId: GRANT_PROFILE.presetId, signal: expect.any(AbortSignal),
    });
    for (const operation of Object.values(grants)) expect(operation).not.toHaveBeenCalled();
    expect(runControls.refresh).not.toHaveBeenCalled();
    clickButton(document.body, "Back to conversation");
    expect(onClose).toHaveBeenCalledOnce();
    expect(document.body.querySelector(".profile-details")).toBeNull();
  });

  test("renders backend lifecycle phases separately and profiles as inspection only", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    const header = document.body.querySelector<HTMLElement>(".system-surface__hero");
    expect(
      header?.querySelector("#system-surface-title")?.textContent,
    ).toBe("Branespace Settings");
    expect(header?.querySelector(".system-surface__eyebrow")).toBeNull();
    expect(header?.textContent).not.toContain(
      "Manage registries, plugins, provider settings, and profiles.",
    );
    expect(
      Array.from(
        document.body.querySelectorAll<HTMLElement>(
          '.system-tabs [role="tab"]',
        ),
        (tab) => tab.textContent,
      ),
    ).toEqual([
      "Overview",
      "Health",
      "Registries",
      "Plugins",
      "Connections",
      "Browsers",
      "Data Authority",
      "Permissions",
      "Profiles",
      "Managed Hosts",
    ]);
    expect(
      document.body.querySelector("#system-panel-overview .system-health"),
    ).toBeNull();
    expect(document.body.querySelectorAll(".system-overview-card.br-card")).toHaveLength(3);
    expect(document.body.querySelector(".system-token-usage")?.textContent).toContain("Token usage");
    expect(document.body.querySelectorAll(".system-overview-card .br-pie")).toHaveLength(2);
    expect(document.body.textContent).toContain("Published capabilities");
    expect(document.body.textContent).not.toContain("Browser state is a disposable projection");
    const overviewTooltipTriggers = document.body.querySelectorAll<HTMLElement>(
      ".system-overview-stat",
    );
    expect(overviewTooltipTriggers).toHaveLength(6);
    overviewTooltipTriggers[0]?.focus();
    await waitFor(() => overviewTooltipTriggers[0]?.hasAttribute("aria-describedby"));
    const visibleTooltipId = overviewTooltipTriggers[0]?.getAttribute(
      "aria-describedby",
    );
    const tooltip = document.getElementById(visibleTooltipId ?? "");
    expect(tooltip?.getAttribute("role")).toBe("tooltip");
    expect(tooltip?.closest(".system-surface, .system-panel, .br-card")).toBeNull();
    expect(tooltip?.textContent).toContain("Plugins currently found in your configured sources");
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    await waitFor(() => document.getElementById(visibleTooltipId ?? "") === null);

    clickButton(host, "Health");
    const healthPanel = document.body.querySelector<HTMLElement>("#system-panel-health");
    expect(healthPanel?.hidden).toBe(false);
    await waitFor(() => healthPanel?.querySelector("tbody th") !== null);
    expect(healthPanel?.querySelector(".ui-key-value-table")).not.toBeNull();
    expect(healthPanel?.querySelector("thead")).toBeNull();
    expect(healthPanel?.textContent).not.toContain("Live Core projection");
    expect(healthPanel?.querySelector("tbody th")?.textContent).toBe("Database");
    expect(healthPanel?.querySelector("tbody td")?.textContent).toBe("Pass");
    clickButton(host, "Plugins");

    const card = document.body.querySelector<HTMLElement>(".plugin-card");
    expect(card?.textContent).toContain("Example plugin");
    // An available plugin's card is quiet: its version, and no lifecycle sentence or status.
    expect(card?.querySelector(".plugin-version")?.textContent).toBe("v1.0.0");
    expect(card?.querySelector(".plugin-status")).toBeNull();
    expect(card?.textContent).not.toContain("not installed");
    expect(card?.querySelector(".plugin-phases")).toBeNull();
    const lifecycleHelp = buttonByLabel(document.body, "About plugin lifecycle");
    lifecycleHelp.focus();
    await waitFor(() =>
      describedTooltip(lifecycleHelp)?.textContent?.includes(
        "reconnect or restart",
      ),
    );
    expect(describedTooltip(lifecycleHelp)?.textContent).toContain(
      "Enable and activate a plugin to use it",
    );
    expect(describedTooltip(lifecycleHelp)?.textContent).toContain(
      "Follow the instructions shown after each change",
    );
    buttonByLabel(document.body, "Actions and details for Example plugin").dispatchEvent(
      new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }),
    );
    await Promise.resolve();
    const pluginMenu = document.querySelector<HTMLElement>(
      '.plugin-card-menu__panel[role="menu"]',
    );
    expect(pluginMenu).not.toBeNull();
    expect(card?.contains(pluginMenu)).toBe(false);
    expect(pluginMenu?.textContent).toContain("Open details");
    expect(pluginMenu?.textContent).not.toContain("SourceYes");
    const install = pluginMenu!.querySelector<HTMLElement>('[role="menuitem"][aria-disabled="true"]')!;
    expect(install.textContent).toBe("Install");
    expect(install.getAttribute("aria-disabled")).toBe("true");
    const openDetails = [...pluginMenu!.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Open details")!;
    openDetails.focus();
    openDetails.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await Promise.resolve();
    const details = document.body.querySelector<HTMLDivElement>(
      ".plugin-detail-dialog",
    );
    // The lifecycle track leads; the exact facts stay in Technical details.
    expect(details?.querySelector('[aria-label="Lifecycle"]')?.textContent).toContain("Enabled");
    clickButton(details!, "Technical details");
    const facts = details?.querySelector('table[aria-label="Technical details"]')?.textContent;
    for (const fact of ["SourceYes", "InstalledNo", "EnabledNo", "ActivationNot installed", "RuntimeNot loaded"]) {
      expect(facts).toContain(fact);
    }
    buttonByLabel(details!, "Close plugin details").click();
    await Promise.resolve();
    expect(document.body.textContent).toContain("Command authority is unavailable");

    clickButton(host, "Profiles");
    const category = profileCategoryTabs(host);
    expect(category.querySelector('[aria-selected="true"]')?.textContent).toBe("Run profiles");
    expect(Array.from(category.querySelectorAll('[role="tab"]'), option => option.textContent)).toEqual([
      "Run profiles",
      "Embedding profiles",
      "Memory collections",
      "Capability contracts",
    ]);
    selectProfileCategory(host, "contracts");
    clickButton(host, "View Agent Run contracts");
    clickButton(document.body, "View details for agent.run.model-only.v1");
    expect(document.body.textContent).toContain("model-only.v1");
    expect(document.body.textContent).toContain("Capability contracts");

    expect(fetchMock.mock.calls.map(([input]) => String(input))).toEqual([
      "/api/v1/plugins",
      "/api/v1/plugins/preflight",
      "/api/v1/plugins/runtime",
      "/api/v1/activated-plugin-contracts",
      "/api/v1/plugin-contracts",
      "/api/v1/status",
      "/api/v1/plugins/runtime",
    ]);
    for (const [, init] of fetchMock.mock.calls) {
      expect(init).toMatchObject({ cache: "no-store", credentials: "omit" });
    }
  });

  test("keeps profile management compact and exposes persistent guidance through accessible help", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    clickButton(host, "Profiles");

    expect(document.body.querySelector(".profiles-agenda__heading")).toBeNull();
    expect(document.body.querySelector(".profile-inventory__header")).toBeNull();
    expect(document.body.querySelector(".profile-boundary-note")).toBeNull();
    expect(document.body.querySelector(".profile-panel-toolbar h4")).toBeNull();

    const createProfile = buttonByLabel(document.body, "Create profile");
    const agendaToolbar = document.body.querySelector(".profile-agenda-toolbar");
    const runPanel = document.body.querySelector('[aria-label="Run profiles"]');
    expect(runPanel?.classList.contains("profile-agenda-panel")).toBe(false);
    expect(agendaToolbar?.contains(createProfile)).toBe(true);
    expect(runPanel?.contains(createProfile)).toBe(false);
    expect(runPanel?.querySelector(".profile-panel-toolbar")).toBeNull();
    const createDescriptionId = createProfile.getAttribute("aria-describedby");
    const createTooltip = createDescriptionId
      ? document.getElementById(createDescriptionId)
      : null;
    createProfile.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    await waitFor(() => createTooltip?.textContent?.includes("Basic Inference, Agent or Router"));
    expect(
      document.body.querySelector('button[aria-label="About run profiles"]'),
    ).toBeNull();
    expect(createTooltip?.textContent).toContain(
      "Add MCP connections and tools to any Agent profile",
    );

    selectProfileCategory(host, "embedding");
    const embeddingPanel = document.body.querySelector(
      '[aria-label="Embedding target presets"]',
    );
    expect(embeddingPanel?.querySelector(".system-chart__eyebrow")).toBeNull();
    expect(embeddingPanel?.querySelector(".profile-inventory__header")).toBeNull();
    expect(embeddingPanel?.querySelector(".profile-boundary-note")).toBeNull();
    const createEmbedding = buttonByLabel(document.body, "Create embedding target");
    expect(agendaToolbar?.contains(createEmbedding)).toBe(true);
    expect(embeddingPanel?.contains(createEmbedding)).toBe(false);
    expect(
      embeddingPanel?.querySelector(".profile-panel-toolbar"),
    ).toBeNull();

    const help = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="About embedding profiles"]',
    );
    const descriptionId = help?.getAttribute("aria-describedby");
    const tooltip = descriptionId
      ? document.getElementById(descriptionId)
      : null;
    help?.focus();
    await waitFor(() =>
      tooltip?.textContent?.includes("Embedding profiles are independent"),
    );
    expect(help).not.toBeNull();
    expect(tooltip?.getAttribute("role")).toBe("tooltip");
    expect(tooltip?.textContent).toContain(
      "Embedding profiles are independent from inference",
    );
    expect(tooltip?.textContent).toContain("never mutates existing corpora");

    selectProfileCategory(host, "contracts");
    const contractsPanel = document.body.querySelector(
      '[aria-label="Capability contract profiles"]',
    );
    const contractsHelp = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="About capability contract profiles"]',
    );
    expect(contractsHelp).not.toBeNull();
    expect(agendaToolbar?.contains(contractsHelp)).toBe(true);
    expect(contractsPanel?.contains(contractsHelp)).toBe(false);
    expect(
      contractsPanel?.querySelector(".profile-panel-toolbar"),
    ).toBeNull();
    expect(document.body.textContent).not.toContain("Create embedding target");
  });

  test("distinguishes a Core state reload from a required process restart", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { restartPending: true })),
    );
    const { host: _host } = renderSystem(undefined);

    await waitFor(() => document.body.textContent?.includes("Branespace restart required"));

    expect(
      document.body.querySelector<HTMLButtonElement>(
        'button[aria-label="Refresh system settings"]',
      )?.disabled,
    ).toBe(false);
    expect(document.body.textContent).toContain("Restart Branespace to apply the plugin changes");
    expect(document.body.textContent).toContain(
      "refreshing the browser is not enough",
    );
  });

  test("keeps refreshed system projections visibly busy", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    await waitFor(
      () => !buttonByLabel(document.body, "Refresh system settings").disabled,
    );
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    fetchMock.mockImplementation(async (input) => {
      await refreshGate;
      return jsonResponse(readProjection(String(input)));
    });

    clickButton(host, "Refresh system settings");

    await waitFor(() => fetchMock.mock.calls.length >= 10);
    const overview = document.body.querySelector<HTMLElement>(
      '#system-panel-overview:not([hidden])',
    );
    const overviewStatus = overview?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(overviewStatus?.textContent).toBe(
      "Refreshing overview…",
    );
    expect(
      overviewStatus?.classList.contains("ui-loading-indicator--circular"),
    ).toBe(true);

    expect(document.getElementById("system-panel-settings")).toBeNull();
    releaseRefresh?.();
    await waitFor(() => !buttonByLabel(document.body, "Refresh system settings").disabled);
  });

  test("keeps provider-catalog failures visible in profile workflows", async () => {
    const providerMessage = "Unable to reach the local branespace node.";
    const operations = onboardingOperations({
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(document.body, "Refresh profiles").disabled);
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/plugins/runtime") {
        throw new Error(providerMessage);
      }
      return jsonResponse(readProjection(String(input)));
    });
    buttonByLabel(document.body, "Refresh profiles").click();
    await waitFor(() => document.body.textContent?.includes(providerMessage));

    clickButton(host, "Create profile");
    const runEditor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    const runAlert = await waitForElement<HTMLElement>(runEditor, '[role="alert"]');
    expect(runAlert.textContent).toBe(providerMessage);
    expect(
      Array.from(document.body.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === providerMessage,
      ),
    ).toEqual([runAlert]);
    clickButton(runEditor, "Cancel");
    clickButton(document.body, "Close setup");

    selectProfileCategory(host, "embedding");
    const embeddingCreate = buttonByLabel(document.body, "Create embedding target");
    expect(embeddingCreate.disabled).toBe(true);
    const embeddingAlert = Array.from(
      document.body.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).find((candidate) => candidate.textContent === providerMessage);
    expect(embeddingAlert).not.toBeUndefined();
    expect(embeddingAlert?.textContent).toBe(providerMessage);
    expect(embeddingAlert?.closest('[role="dialog"]')).toBeNull();
  });

  test("opens the exact section requested by the product System menu", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [request, setRequest] = createSignal<
      { id: number; section: "overview" | "plugins" | "profiles" } | undefined
    >();
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={undefined}
          pluginSettings={undefined}
          sectionRequest={request()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    setRequest({ id: 1, section: "plugins" });
    await waitFor(
      () =>
        document.body
          .querySelector("#system-tab-plugins")
          ?.getAttribute("aria-selected") === "true",
    );
    setRequest({ id: 2, section: "profiles" });
    await waitFor(
      () =>
        document.body
          .querySelector("#system-tab-profiles")
          ?.getAttribute("aria-selected") === "true",
    );
  });

  test("opens Connections from a generic data-authority blocker action", async () => {
    const domainRecordAuthorities = authorityOperations({
      listDomainRecordAuthorities: vi.fn().mockResolvedValue({
        authorities: [blockedAuthority("connection_unavailable")],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      undefined,
      undefined,
      domainRecordAuthorities,
    );

    clickButton(host, "Data Authority");
    await waitFor(() => document.body.querySelector('[aria-label="Manage location"]') !== null);
    await waitFor(
      () =>
        document.body.querySelector(".domain-authority-inventory__module")
          ?.textContent === "Example plugin",
    );
    expect(
      document.body.querySelector(".domain-authority-inventory__module")?.textContent,
    ).toBe("Example plugin");
    expect(document.body.querySelector(".domain-authority-inventory__table")?.textContent).not.toContain(PLUGIN_ID);
    clickButton(host, "Manage location");
    expect(
      document.body.querySelector(".br-dialog-window__title")?.textContent,
    ).toBe("Example plugin data location");
    document.body.querySelector<HTMLButtonElement>('[data-kind="external_provider"] .br-accordion__trigger')!.click();
    await waitFor(() => document.body.textContent?.includes("Open connections"));
    clickButton(host, "Open connections");

    expect(
      document.body
        .querySelector("#system-tab-connections")
        ?.getAttribute("aria-selected"),
    ).toBe("true");
    expect(
      document.body.querySelector<HTMLElement>("#system-panel-connections")?.hidden,
    ).toBe(false);
    expect(document.body.querySelector(".system-agenda-dialog-layer")).toBeNull();
  });

  test("opens the declaring module settings from its exact blocker", async () => {
    const pluginSettings = {
      listPluginSettings: vi
        .fn<PluginSettingsOperations["listPluginSettings"]>()
        .mockResolvedValue(settingsList(settingsSnapshot("revision-1", "safe"))),
      replacePluginSettings: vi.fn(),
    };
    const domainRecordAuthorities = authorityOperations({
      listDomainRecordAuthorities: vi.fn().mockResolvedValue({
        authorities: [blockedAuthority("settings_required")],
      }),
    });
    const onOpenModuleSettings = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined}
      pluginSettings={pluginSettings} domainRecordAuthorities={domainRecordAuthorities}
      onOpenModuleSettings={onOpenModuleSettings} />, host));

    clickButton(host, "Data Authority");
    await waitFor(() => document.body.querySelector('[aria-label="Manage location"]') !== null);
    clickButton(host, "Manage location");
    document.body.querySelector<HTMLButtonElement>('[data-kind="external_provider"] .br-accordion__trigger')!.click();
    await waitFor(() => document.body.textContent?.includes("Open module settings"));
    clickButton(document.body, "Open module settings");

    expect(onOpenModuleSettings).toHaveBeenCalledExactlyOnceWith(PLUGIN_ID);
    expect(document.body.querySelector("#system-tab-settings")).toBeNull();
    expect(document.body.querySelector(".system-agenda-dialog-layer")).toBeNull();
  });

  test("refreshes Core projections after onboarding expands the runtime", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [revision, setRevision] = createSignal(0);
    let configured = false;
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn(async () => configured ? defaultSequentialCatalog() : { defaultPresetId: null, presets: [] }),
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const disposeSolid = render(
      () => (
        <SystemSurface
          coreConfigurationRevision={revision()}
          compositionPresets={operations}
          pluginLifecycle={undefined}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(document.body, "Refresh profiles").disabled);
    expect(document.body.textContent).toContain("No run profiles yet");
    configured = true;
    setRevision(1);
    await waitFor(() => document.body.textContent?.includes("Agent profile — gpt-5.6"));
    expect(operations.listSequentialCompositionPresets).toHaveBeenCalledTimes(2);
    expect(operations.applyOnboarding).not.toHaveBeenCalled();
  });

  test("refreshes durable projections when locked command authority becomes available", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const operations = lifecycleOperations({});
    const [availableOperations, setAvailableOperations] =
      createSignal<PluginLifecycleOperations | undefined>(operations);
    const disposeSolid = render(
      () => (
        <SystemSurface
          pluginLifecycle={availableOperations()}
          pluginSettings={undefined}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    clickButton(host, "Plugins");
    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    setAvailableOperations(undefined);
    await Promise.resolve();
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );

    setAvailableOperations(operations);

    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
    await waitFor(() => document.querySelector(".plugin-card .plugin-status")?.textContent === "Local source v1.1.0");
  });
});
