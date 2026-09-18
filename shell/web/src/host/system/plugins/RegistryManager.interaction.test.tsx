import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../../../bridge/transport/apiClient";
import type {
  PluginRegistryCatalogPage,
  PluginRegistryList,
  PluginRegistryOperations,
  PluginRegistryProbe,
  PluginRegistrySource,
} from "../../../contracts/plugins/pluginRegistry";
import { RegistryManager } from "./RegistryManager";

const IDENTITY = `sha256:${"a".repeat(64)}`;
const FINGERPRINT = `sha256:${"b".repeat(64)}`;
const activeDisposers: Array<() => void> = [];

describe("RegistryManager trusted interaction boundary", () => {
  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test("keeps official Check disabled until Core supplies the recommendation", async () => {
    let resolveListing: ((value: PluginRegistryList) => void) | undefined;
    const pendingListing = new Promise<PluginRegistryList>((resolve) => {
      resolveListing = resolve;
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockReturnValue(pendingListing);
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>();
    const { host } = renderManager(
      operations({ listPluginRegistries, probePluginRegistry }),
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    expect(button(host, "Check registry").disabled).toBe(true);
    expect(
      host.querySelector<HTMLElement>(".ui-loading-indicator")?.textContent,
    ).toBe("Loading registry sources from Core…");
    expect(
      host.querySelector<HTMLElement>(".registry-manager")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");
    expect(host.textContent).toContain("Waiting for Core's local recommendation");
    expect(host.textContent).not.toContain("https://registry.branespace.ai");
    expect(probePluginRegistry).not.toHaveBeenCalled();

    resolveListing?.(listing([]));
    await waitFor(() => !button(host, "Check registry").disabled);
    expect(host.querySelector(".ui-loading-indicator")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".registry-manager")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
    expect(host.textContent).toContain("https://registry.branespace.ai");
  });

  test("keeps an animated status visible while refreshing an existing source list", async () => {
    let resolveRefresh: ((value: PluginRegistryList) => void) | undefined;
    const pendingRefresh = new Promise<PluginRegistryList>((resolve) => {
      resolveRefresh = resolve;
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockReturnValueOnce(pendingRefresh);
    const { host } = renderSystemManager(
      operations({ listPluginRegistries }),
    );

    await waitFor(() => host.textContent?.includes(source().displayName));
    const refresh = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Refresh registry sources"]',
    );
    expect(refresh).not.toBeNull();
    refresh?.click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    const indicator = host.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe("Loading registry sources from Core…");
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(
      host.querySelector<HTMLElement>(".registry-agenda")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");
    expect(host.textContent).toContain(source().displayName);

    resolveRefresh?.(listing([source()]));
    await waitFor(() => host.querySelector(".ui-loading-indicator") === null);
    expect(refresh?.disabled).toBe(false);
  });

  test("does not contact a registry until Check, then pins the checked identity on add", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([source()]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockResolvedValue({ source: source(), changed: true });
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>();
    const onEnabledStateChange = vi.fn();
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
        listPluginRegistryCatalog,
      }),
      onEnabledStateChange,
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    expect(host.textContent).toContain("https://registry.branespace.ai");
    expect(probePluginRegistry).not.toHaveBeenCalled();
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();

    button(host, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    const proof = host.querySelector<HTMLElement>(".registry-proof");
    expect(proof?.textContent).toContain("ai.branespace.registry.official");
    expect(proof?.textContent).toContain(IDENTITY);
    expect(proof?.textContent).toContain("Core-validated endpoint");
    expect(proof?.textContent).toContain("https://registry.branespace.ai");
    expect(proof?.textContent).toContain("Core-validated catalog API");
    expect(proof?.textContent).toContain(
      "https://registry.branespace.ai/api/registry/v1",
    );
    expect(proof?.textContent).toContain("Presented key fingerprints");
    expect(proof?.textContent).not.toContain("Trusted key fingerprints");
    expect(proof?.textContent).toContain(FINGERPRINT);
    expect(proof?.textContent).toContain("no out-of-band release pin");
    expect(proof?.textContent).toContain("exact presented identity");
    expect(proof?.textContent).toContain(
      "not publisher, release, or package authentication",
    );
    expect(host.textContent).toContain("Browsing only");

    button(host, "Confirm and add registry").click();
    await waitFor(() => addPluginRegistry.mock.calls.length === 1);
    expect(addPluginRegistry).toHaveBeenCalledWith({
      kind: "official",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
      displayName: "Official Branespace Registry",
      enabled: true,
      priority: 0,
      expectedRegistryId: "ai.branespace.registry.official",
      expectedIdentityDigest: IDENTITY,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(onEnabledStateChange).toHaveBeenLastCalledWith(true);
  });

  test("recognizes an exact configured registry instead of attempting a duplicate add", async () => {
    const configured = source();
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>();
    const { host } = renderManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([configured])),
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => host.textContent?.includes(configured.displayName));
    button(host, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);

    const alreadyAdded = button(host, "Registry already added and enabled");
    expect(alreadyAdded.disabled).toBe(true);
    expect(addPluginRegistry).not.toHaveBeenCalled();
  });

  test("recognizes an exact registry created during an add conflict", async () => {
    const configured = source();
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([configured]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source identity conflict.", "http", 409),
      );
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    button(host, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    button(host, "Confirm and add registry").click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(addPluginRegistry).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("already added and enabled");
    expect(host.textContent).not.toContain("newer registry-source revision");
  });

  test("rejects a registry without anonymous catalog access", async () => {
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>();
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue({ ...probe(), anonymousAccess: false });
    const { host } = renderManager(
      operations({ probePluginRegistry, addPluginRegistry }),
    );

    await waitFor(() => host.textContent?.includes("Official Branespace Registry"));
    button(host, "Check registry").click();
    await waitFor(() => host.textContent?.includes("requires authentication"));
    expect(button(host, "Confirm and add registry").disabled).toBe(true);
    expect(addPluginRegistry).not.toHaveBeenCalled();
  });

  test("describes custom confirmation as metadata-only trust on first use", async () => {
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const { host } = renderManager(operations({ probePluginRegistry }));

    await waitFor(() => host.textContent?.includes("Custom registry"));
    host.querySelector<HTMLInputElement>('input[value="custom"]')?.click();
    setInput(
      host.querySelector<HTMLInputElement>('input[type="url"]'),
      "https://registry.company.example",
    );
    button(host, "Check registry").click();

    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    const proof = host.querySelector<HTMLElement>(".registry-proof");
    expect(proof?.textContent).toContain("trust on first use");
    expect(proof?.textContent).toContain("metadata browsing only");
    expect(proof?.textContent).toContain(
      "not publisher, release, or package authentication",
    );
    expect(proof?.textContent).not.toContain("out-of-band release pin");
  });

  test("replaces the complete mutable source document at its current revision", async () => {
    const current = source();
    const updated = source({
      displayName: "Renamed registry",
      enabled: false,
      priority: 42,
      revision: "rev_00000000000000000000000000000002",
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([current]))
      .mockResolvedValueOnce(listing([updated]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockResolvedValue({ source: updated, changed: true });
    const { host } = renderManager(
      operations({ listPluginRegistries, updatePluginRegistry }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    openRegistryMenu(host);
    menuButton("Edit source").click();
    setInput(input(host, "Registry display name"), "Renamed registry");
    setInput(input(host, "Registry priority"), "42");
    input(host, "Registry enabled").click();
    button(host, "Save source revision").click();

    await waitFor(() => updatePluginRegistry.mock.calls.length === 1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: current.sourceId,
      expectedRevision: current.revision,
      displayName: "Renamed registry",
      enabled: false,
      priority: 42,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("saved at a new Core revision"));
    expect(listPluginRegistries).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Renamed registry");
  });

  test("preserves an edit draft after a stale CAS conflict without retry", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source revision conflict.", "http", 409),
      );
    const inspectPluginRegistry = vi
      .fn<PluginRegistryOperations["inspectPluginRegistry"]>();
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        inspectPluginRegistry,
        updatePluginRegistry,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    openRegistryMenu(host);
    menuButton("Edit source").click();
    setInput(input(host, "Registry display name"), "My preserved draft");
    setInput(input(host, "Registry priority"), "17");
    button(host, "Save source revision").click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(inspectPluginRegistry).not.toHaveBeenCalled();
    expect(host.textContent).toContain("command was not retried");
    expect(input(host, "Registry display name").value).toBe("My preserved draft");
    expect(input(host, "Registry priority").value).toBe("17");
  });

  test("refetches a CAS conflict without retry and browses only on explicit action", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source revision conflict.", "http", 409),
      );
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockResolvedValue(catalog());
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        updatePluginRegistry,
        listPluginRegistryCatalog,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    openRegistryMenu(host);
    menuButton("Disable").click();
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("command was not retried");

    await waitFor(() => registryMenuTrigger(host)?.getAttribute("aria-expanded") === "false");
    openRegistryMenu(host);
    await waitFor(() => document.body.textContent?.includes("Browse catalog"));
    menuButton("Browse catalog").click();
    await waitFor(() => host.textContent?.includes("Example memory"));
    expect(host.textContent).toContain("Registry publisher claim");
    expect(host.textContent).toContain("Registry trust-mode claim");
    expect(host.textContent).toContain("Registry verification claim");
    expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    expect(listPluginRegistryCatalog).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      page: 1,
      pageSize: 24,
      query: "",
      signal: expect.any(AbortSignal),
    });
    expect(
      Array.from(host.querySelectorAll("button")).some((item) =>
        /install|acquire/i.test(item.textContent ?? ""),
      ),
    ).toBe(false);
  });

  test("inspects and refetches an ambiguous edit without replaying the command", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Unable to reach the local branespace node.", "network"),
      );
    const inspectPluginRegistry = vi
      .fn<PluginRegistryOperations["inspectPluginRegistry"]>()
      .mockResolvedValue({
        ...source(),
        displayName: "Core-observed name",
        priority: 33,
        revision: "rev_00000000000000000000000000000002",
      });
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        inspectPluginRegistry,
        updatePluginRegistry,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    openRegistryMenu(host);
    menuButton("Edit source").click();
    setInput(input(host, "Registry display name"), "Uncertain edit");
    setInput(input(host, "Registry priority"), "33");
    button(host, "Save source revision").click();
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      expectedRevision: source().revision,
      displayName: "Uncertain edit",
      enabled: true,
      priority: 33,
      signal: expect.any(AbortSignal),
    });
    expect(inspectPluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
    });
    expect(host.textContent).toContain("revision rev_00000000000000000000000000000002");
    expect(host.textContent).toContain("outcome may be unknown");
    expect(host.textContent).toContain("command was not retried");
  });

  test("presents saved sources by priority then source identity", async () => {
    const later = source({
      sourceId: "registry_source_00000000000000000000000000000002",
      displayName: "Later registry",
      priority: 10,
    });
    const earlier = source({
      sourceId: "registry_source_00000000000000000000000000000001",
      displayName: "Earlier registry",
      priority: 10,
    });
    const lastPriority = source({
      sourceId: "registry_source_00000000000000000000000000000000",
      displayName: "Last priority",
      priority: 20,
    });
    const { host } = renderManager(
      operations({
        listPluginRegistries: vi
          .fn()
          .mockResolvedValue(listing([lastPriority, later, earlier])),
      }),
    );

    await waitFor(() => host.textContent?.includes("Later registry"));
    expect(
      Array.from(host.querySelectorAll(".registry-source-card h4")).map(
        (heading) => heading.textContent,
      ),
    ).toEqual(["Earlier registry", "Later registry", "Last priority"]);
  });

  test("ports the registry menu outside contained cards and light-dismisses it", async () => {
    const { host } = renderManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([source()])),
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    const trigger = registryMenuTrigger(host);
    const card = trigger?.closest(".registry-source-card");
    trigger?.click();
    await waitFor(() => document.body.querySelector('[role="menu"]') !== null);

    const panel = document.body.querySelector<HTMLElement>('[role="menu"]');
    expect(panel).not.toBeNull();
    expect(card?.contains(panel ?? null)).toBe(false);
    expect(trigger?.getAttribute("aria-expanded")).toBe("true");

    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    await waitFor(() => document.body.querySelector('[role="menu"]') === null);
    expect(trigger?.getAttribute("aria-expanded")).toBe("false");
  });

  test("renders System Settings as a compact sorted inventory instead of the onboarding form", async () => {
    const later = source({
      sourceId: "registry_source_00000000000000000000000000000002",
      displayName: "Later registry",
      priority: 20,
    });
    const earlier = source({
      sourceId: "registry_source_00000000000000000000000000000001",
      displayName: "Earlier registry",
      priority: 10,
    });
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>();
    const { host } = renderSystemManager(
      operations({
        listPluginRegistries: vi
          .fn()
          .mockResolvedValue(listing([later, earlier])),
        probePluginRegistry,
      }),
    );

    await waitFor(() => host.querySelectorAll("tbody tr").length === 2);
    expect(host.querySelector(".registry-agenda")).not.toBeNull();
    expect(host.querySelector(".registry-manager__heading")).toBeNull();
    expect(host.querySelector('input[type="radio"]')).toBeNull();
    expect(host.querySelector("caption")?.textContent).toBe(
      "Configured registry sources",
    );
    expect(
      host
        .querySelector(".registry-inventory__scroll")
        ?.classList.contains("system-inventory__scroll"),
    ).toBe(true);
    expect(
      host
        .querySelector(".registry-inventory__table")
        ?.classList.contains("system-inventory__table"),
    ).toBe(true);
    expect(
      Array.from(host.querySelectorAll<HTMLTableRowElement>("tbody tr")).map(
        (row) => row.dataset.registrySourceId,
      ),
    ).toEqual([earlier.sourceId, later.sourceId]);
    expect(button(host, "Add registry")).not.toBeNull();
    expect(button(host, "Details")).not.toBeNull();
    expect(button(host, "Edit")).not.toBeNull();
    expect(button(host, "Disable")).not.toBeNull();
    expect(button(host, "Browse")).not.toBeNull();
    expect(button(host, "Delete")).not.toBeNull();
    expect(probePluginRegistry).not.toHaveBeenCalled();
  });

  test("keeps System registry addition inert until explicit Check and pins the checked identity", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([source()]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockResolvedValue({ source: source(), changed: true });
    const { host } = renderSystemManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => !button(host, "Add registry").disabled);
    button(host, "Add registry").click();
    await waitFor(() => host.querySelector('[role="dialog"]') !== null);
    expect(probePluginRegistry).not.toHaveBeenCalled();

    button(host, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    expect(host.textContent).toContain("exact presented identity");
    button(host, "Confirm and add").click();

    await waitFor(() => addPluginRegistry.mock.calls.length === 1);
    expect(addPluginRegistry).toHaveBeenCalledWith({
      kind: "official",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
      displayName: "Official Branespace Registry",
      enabled: true,
      priority: 0,
      expectedRegistryId: "ai.branespace.registry.official",
      expectedIdentityDigest: IDENTITY,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(host.textContent).toContain("was added and enabled");
  });

  test("discards a checked identity when the System add dialog is dismissed", async () => {
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const { host } = renderSystemManager(
      operations({ probePluginRegistry }),
    );

    await waitFor(() => !button(host, "Add registry").disabled);
    button(host, "Add registry").click();
    button(host, "Check registry").click();
    await waitFor(() => host.textContent?.includes("Confirm and add"));
    host.querySelector<HTMLButtonElement>(
      'button[aria-label="Close Add plugin registry"]',
    )?.click();
    await waitFor(() => host.querySelector('[role="dialog"]') === null);

    button(host, "Add registry").click();
    await waitFor(() => host.querySelector('[role="dialog"]') !== null);
    expect(host.textContent).toContain("Check registry");
    expect(host.textContent).not.toContain("Confirm and add");
    expect(probePluginRegistry).toHaveBeenCalledTimes(1);
  });

  test("traps keyboard focus in the System registry dialog and restores its trigger", async () => {
    const { host } = renderSystemManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([source()])),
      }),
    );

    await waitFor(() => host.querySelector("tbody tr") !== null);
    const trigger = button(host, "Details");
    trigger.focus();
    trigger.click();
    await waitFor(() => host.querySelector('[role="dialog"]') !== null);
    const dialog = host.querySelector<HTMLElement>('[role="dialog"]');
    const closeButton = host.querySelector<HTMLButtonElement>(
      'button[aria-label="Close Official Branespace Registry"]',
    );
    const footerButton = button(host, "Close");
    await waitFor(() => document.activeElement === closeButton);

    closeButton?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true }),
    );
    expect(document.activeElement).toBe(footerButton);
    footerButton.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Tab", bubbles: true }),
    );
    expect(document.activeElement).toBe(closeButton);

    dialog?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    await waitFor(() => document.activeElement === trigger);
  });

  test("updates a System registry through its exact-revision edit dialog", async () => {
    const current = source();
    const updated = source({
      displayName: "Private engineering registry",
      enabled: false,
      priority: 30,
      revision: "rev_00000000000000000000000000000002",
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([current]))
      .mockResolvedValueOnce(listing([updated]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockResolvedValue({ source: updated, changed: true });
    const { host } = renderSystemManager(
      operations({ listPluginRegistries, updatePluginRegistry }),
    );

    await waitFor(() => host.querySelector("tbody tr") !== null);
    button(host, "Edit").click();
    await waitFor(() => host.querySelector('[role="dialog"]') !== null);
    setInput(input(host, "Registry display name"), "Private engineering registry");
    setInput(input(host, "Registry priority"), "30");
    input(host, "Registry enabled").click();
    button(host, "Save changes").click();

    await waitFor(() => updatePluginRegistry.mock.calls.length === 1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: current.sourceId,
      expectedRevision: current.revision,
      displayName: "Private engineering registry",
      enabled: false,
      priority: 30,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(host.textContent).toContain("Private engineering registry");
  });

  test("requires explicit System delete confirmation and browses without offering acquisition", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockResolvedValueOnce(listing([]));
    const deletePluginRegistry = vi
      .fn<PluginRegistryOperations["deletePluginRegistry"]>()
      .mockResolvedValue({ source: source({ status: "deleted" }), changed: true });
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockResolvedValue(catalog());
    const { host } = renderSystemManager(
      operations({
        listPluginRegistries,
        deletePluginRegistry,
        listPluginRegistryCatalog,
      }),
    );

    await waitFor(() => host.querySelector("tbody tr") !== null);
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    button(host, "Browse").click();
    await waitFor(() => host.textContent?.includes("Example memory"));
    expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    expect(
      Array.from(host.querySelectorAll(".registry-catalog article")).every(
        (card) =>
          card.textContent?.includes(
            "Acquisition unavailable in this release.",
          ),
      ),
    ).toBe(true);
    expect(
      Array.from(host.querySelectorAll("button")).some((item) =>
        /install|acquire/i.test(item.textContent ?? ""),
      ),
    ).toBe(false);
    button(host, "Close").click();
    await waitFor(() => host.querySelector('[role="dialog"]') === null);

    button(host, "Delete").click();
    await waitFor(() => host.querySelector('[role="dialog"]') !== null);
    expect(deletePluginRegistry).not.toHaveBeenCalled();
    button(host, "Delete registry").click();
    await waitFor(() => deletePluginRegistry.mock.calls.length === 1);
    expect(deletePluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      expectedRevision: source().revision,
      signal: expect.any(AbortSignal),
    });
  });

  test("surfaces an uncertain delete after reconciliation removes its source", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockResolvedValueOnce(listing([]));
    const deletePluginRegistry = vi
      .fn<PluginRegistryOperations["deletePluginRegistry"]>()
      .mockRejectedValue(new Error("transport interrupted"));
    const { host } = renderSystemManager(
      operations({ listPluginRegistries, deletePluginRegistry }),
    );

    await waitFor(() => host.querySelector("tbody tr") !== null);
    button(host, "Delete").click();
    button(host, "Delete registry").click();

    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(host.textContent).toContain("The outcome may be unknown");
    expect(host.textContent).toContain("command was not retried");
  });
});

function renderManager(
  registryOperations: PluginRegistryOperations,
  onEnabledStateChange?: (ready: boolean) => void,
  context: "onboarding" | "system" = "onboarding",
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <RegistryManager
        operations={registryOperations}
        context={context}
        onEnabledStateChange={onEnabledStateChange}
      />
    ),
    host,
  );
  activeDisposers.push(() => {
    disposeSolid();
    host.remove();
  });
  return { host };
}

function renderSystemManager(registryOperations: PluginRegistryOperations) {
  return renderManager(registryOperations, undefined, "system");
}

function operations(
  overrides: Partial<PluginRegistryOperations>,
): PluginRegistryOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    listPluginRegistries:
      overrides.listPluginRegistries ?? vi.fn().mockResolvedValue(listing([])),
    inspectPluginRegistry: overrides.inspectPluginRegistry ?? unexpected,
    probePluginRegistry: overrides.probePluginRegistry ?? unexpected,
    addPluginRegistry: overrides.addPluginRegistry ?? unexpected,
    updatePluginRegistry: overrides.updatePluginRegistry ?? unexpected,
    deletePluginRegistry: overrides.deletePluginRegistry ?? unexpected,
    listPluginRegistryCatalog:
      overrides.listPluginRegistryCatalog ?? unexpected,
  };
}

function listing(sources: readonly PluginRegistrySource[]): PluginRegistryList {
  return {
    recommended: {
      kind: "official",
      displayName: "Official Branespace Registry",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
    },
    acquisitionAvailable: false,
    acquisitionUnavailableReason: "Browsing only; acquisition is unavailable.",
    sources,
  };
}

function source(
  overrides: Partial<PluginRegistrySource> = {},
): PluginRegistrySource {
  return {
    sourceId: "registry_source_00000000000000000000000000000001",
    kind: "official",
    registryId: "ai.branespace.registry.official",
    displayName: "Official Branespace Registry",
    baseUrl: "https://registry.branespace.ai",
    apiBaseUrl: "https://registry.branespace.ai/api/registry/v1",
    protocolVersion: "1.0",
    anonymousAccess: true,
    enabled: true,
    priority: 0,
    allowInsecureHttp: false,
    identityDigest: IDENTITY,
    revision: "rev_00000000000000000000000000000001",
    status: "active",
    createdAt: "2026-08-20T00:00:00.000Z",
    updatedAt: "2026-08-20T00:00:00.000Z",
    deletedAt: null,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason:
      "Browsing only: plugin acquisition and installation are not available yet.",
    trustedKeys: [
      {
        keyId: "official-2026",
        algorithm: "ed25519",
        fingerprint: FINGERPRINT,
        status: "active",
      },
    ],
    ...overrides,
  };
}

function probe(): PluginRegistryProbe {
  const current = source();
  return {
    registryId: current.registryId,
    registryName: current.displayName,
    baseUrl: current.baseUrl,
    apiBaseUrl: current.apiBaseUrl,
    protocolVersion: current.protocolVersion,
    anonymousAccess: current.anonymousAccess,
    identityDigest: current.identityDigest,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason:
      "Browsing only: plugin acquisition and installation are not available yet.",
    trustedKeys: current.trustedKeys,
  };
}

function catalog(): PluginRegistryCatalogPage {
  return {
    sourceId: source().sourceId,
    registryId: source().registryId,
    page: 1,
    pageSize: 24,
    total: 1,
    totalPages: 1,
    acquisitionAvailable: false,
    items: [
      {
        pluginId: "ai.branespace.memory.example",
        displayName: "Example memory",
        summary: "A bounded catalog fixture.",
        currentVersion: "1.0.0",
        releaseChannel: "stable",
        publisherId: "ai.branespace",
        publisherName: "Branespace",
        publisherVerification: "official",
        trustMode: "sandbox-only",
        verification: "verified",
        categories: ["memory"],
      },
    ],
  };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label,
  );
  if (found === undefined) throw new Error(`Button not found: ${label}`);
  return found;
}

function registryMenuTrigger(root: ParentNode): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(
    'button[aria-label^="Actions and details for"]',
  );
}

function openRegistryMenu(root: ParentNode): void {
  const trigger = registryMenuTrigger(root);
  if (trigger === null) throw new Error("Registry menu trigger was not found.");
  trigger.click();
}

function menuButton(label: string): HTMLButtonElement {
  return button(document.body, label);
}

function input(root: ParentNode, label: string): HTMLInputElement {
  const found = root.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`);
  if (found === null) throw new Error(`Input not found: ${label}`);
  return found;
}

function setInput(element: HTMLInputElement | null, value: string): void {
  if (element === null) throw new Error("Input was not found.");
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for registry interaction state.");
}
