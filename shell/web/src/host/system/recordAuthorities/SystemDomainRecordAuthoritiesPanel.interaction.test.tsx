import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  DomainRecordAuthorityMutationError,
  type DomainRecordAuthority,
  type DomainRecordAuthorityOperations,
} from "../../../contracts/records/domainRecordAuthorities";
import { SystemDomainRecordAuthoritiesPanel } from "./SystemDomainRecordAuthoritiesPanel";

const PLUGIN_ID = "ai.branespace.example.records";
const OTHER_PLUGIN_ID = "ai.branespace.other.records";
const DIGEST = `sha256:${"a".repeat(64)}`;
const disposers: Array<() => void> = [];

describe("System data-authority panel", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  });
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  test("requires exact-scope consent after showing every remote effect", async () => {
    const selected = authority({ selected: "remote", revision: "revision-2" });
    const listDomainRecordAuthorities = vi
      .fn<DomainRecordAuthorityOperations["listDomainRecordAuthorities"]>()
      .mockResolvedValue({ authorities: [authority()] });
    const selectExternalDomainRecordAuthority = vi
      .fn<
        DomainRecordAuthorityOperations["selectExternalDomainRecordAuthority"]
      >()
      .mockResolvedValue(selected);
    const host = mount(
      operations({
        listDomainRecordAuthorities,
        selectExternalDomainRecordAuthority,
      }),
      { moduleName: () => "Example Records" },
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    expect(
      document.body.querySelector(".domain-authority-inventory__module")?.textContent,
    ).toBe("Example Records");
    expect(document.body.querySelector(".domain-authority-inventory__table")?.textContent).not.toContain(PLUGIN_ID);
    expect(document.body.querySelector(".system-inventory__table")).not.toBeNull();
    expect(document.body.textContent).toContain(
      "Data authority decides which copy of a module's records is the official one.",
    );
    openDetails(host);
    expect(
      document.body.querySelector(".br-dialog-window__title")?.textContent,
    ).toBe("Example Records data location");
    openMode(document.body, "external_provider");
    expect(document.body.textContent).toContain("Remote canonical ownership");
    expect(document.body.textContent).toContain("Record data leaves this device");
    expect(document.body.textContent).toContain("Remote records can change");
    expect(document.body.textContent).toContain("No synchronization or fallback");
    expect(document.body.textContent).toContain("Switching changes the visible dataset");
    expect(document.body.textContent).toContain(
      "Changing modes copies or deletes nothing",
    );

    const consent = requiredElement<HTMLInputElement>(
      host,
      '.domain-authority-consent input[type="checkbox"]',
    );
    const select = button(document.body, "Use remote records");
    expect(select.disabled).toBe(true);
    consent.click();
    expect(select.disabled).toBe(false);
    select.click();

    await waitFor(() => selectExternalDomainRecordAuthority.mock.calls.length === 1);
    expect(selectExternalDomainRecordAuthority).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedSettingsRevision: "revision-1",
      modeId: "remote",
      authorizeExactScope: true,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() =>
      document.body.textContent?.includes(
        "Remote records are now authoritative for this module.",
      ),
    );
    expect(document.body.querySelector(".domain-authority-consent")).toBeNull();
    expect(document.body.textContent).toContain("Current");
  });

  test("shows readiness blockers while permitting exact reauthorization only", async () => {
    const blocked = authority({
      selected: "remote",
      remoteReady: false,
      remoteBlockers: ["authorization_required"],
      extraBlockedMode: true,
    });
    const host = mount(
      operations({
        listDomainRecordAuthorities: vi.fn().mockResolvedValue({
          authorities: [blocked],
        }),
      }),
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    openMode(document.body, "external_provider", 1);
    await waitFor(() => document.body.textContent?.includes("Authorize the exact current"));
    const consents = document.body.querySelectorAll<HTMLInputElement>(
      '.domain-authority-consent input[type="checkbox"]',
    );
    expect(consents).toHaveLength(2);
    expect(consents[0]?.disabled).toBe(false);
    expect(consents[1]?.disabled).toBe(true);
    expect(button(document.body, "Authorize exact remote scope").disabled).toBe(true);
    expect(document.body.textContent).toContain("Save this module's settings first.");
    expect(document.body.textContent).toContain("Local records");
  });

  test("switches back to local records with the current settings revision", async () => {
    const selectLocalDomainRecordAuthority = vi
      .fn<DomainRecordAuthorityOperations["selectLocalDomainRecordAuthority"]>()
      .mockResolvedValue(authority({ revision: "revision-3" }));
    const host = mount(
      operations({
        listDomainRecordAuthorities: vi.fn().mockResolvedValue({
          authorities: [
            authority({ selected: "remote", revision: "revision-2" }),
          ],
        }),
        selectLocalDomainRecordAuthority,
      }),
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    openMode(document.body, "core_local");
    button(document.body, "Use local records").click();
    await waitFor(() => selectLocalDomainRecordAuthority.mock.calls.length === 1);
    expect(selectLocalDomainRecordAuthority).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedSettingsRevision: "revision-2",
      signal: expect.any(AbortSignal),
    });
    await waitFor(() =>
      document.body.textContent?.includes(
        "Local records are now authoritative for this module.",
      ),
    );
  });

  test("renders plugin-local authority as same-host and connectionless", async () => {
    const pluginLocal = pluginLocalAuthority();
    const selectExternalDomainRecordAuthority = vi.fn();
    const host = mount(
      operations({
        listDomainRecordAuthorities: vi.fn().mockResolvedValue({
          authorities: [pluginLocal],
        }),
        selectExternalDomainRecordAuthority,
      }),
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    expect(document.body.querySelector(".domain-authority-inventory__table")?.textContent).toContain("Plugin-local records");
    expect(document.body.querySelector(".domain-authority-inventory__table")?.textContent).toContain("Setup needed");
    openDetails(host);
    const mode = requiredElement<HTMLElement>(
      host,
      '[data-kind="plugin_local_provider"]',
    );
    expect(mode.textContent).toContain("Plugin-local records");
    expect(mode.textContent).toContain("same-host, connectionless mode");
    expect(mode.textContent).toContain("private local database");
    expect(mode.textContent).toContain(
      "grants no network or remote-disclosure authority",
    );
    expect(mode.querySelector('.ui-alert--warning')).not.toBeNull();
    expect(mode.textContent).toContain(
      "exact plugin-local runtime is unavailable",
    );
    expect(mode.textContent).not.toContain("remote mode owns");
    expect(mode.textContent).not.toContain("Record data leaves this device");
    expect(mode.querySelector(".domain-authority-consent")).toBeNull();
    expect(mode.querySelector(".domain-authority-mode__body button")).toBeNull();
    expect(selectExternalDomainRecordAuthority).not.toHaveBeenCalled();
  });

  test("keeps an uncertain outcome visible through dialog close and reopen", async () => {
    const outcomeMessage =
      "The data-authority selection outcome is unknown. Refresh before deciding whether to try again.";
    const listDomainRecordAuthorities = vi
      .fn<DomainRecordAuthorityOperations["listDomainRecordAuthorities"]>()
      .mockResolvedValueOnce({
        authorities: [authority(), authority({ pluginId: OTHER_PLUGIN_ID })],
      })
      .mockResolvedValueOnce({
        authorities: [
          authority({ selected: "remote", revision: "revision-2" }),
          authority({ pluginId: OTHER_PLUGIN_ID }),
        ],
      });
    const selectExternalDomainRecordAuthority = vi
      .fn<
        DomainRecordAuthorityOperations["selectExternalDomainRecordAuthority"]
      >()
      .mockRejectedValue(
        new DomainRecordAuthorityMutationError(
          "outcome_unknown",
          outcomeMessage,
        ),
      );
    const host = mount(
      operations({
        listDomainRecordAuthorities,
        selectExternalDomainRecordAuthority,
      }),
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    const dialog = requiredElement<HTMLDivElement>(
      host,
      "[role=\"dialog\"].system-agenda-dialog-layer",
    );
    openMode(dialog, "external_provider");
    requiredElement<HTMLInputElement>(
      dialog,
      '.domain-authority-consent input[type="checkbox"]',
    ).click();
    button(dialog, "Use remote records").click();

    await waitFor(() => listDomainRecordAuthorities.mock.calls.length === 2);
    expect(selectExternalDomainRecordAuthority).toHaveBeenCalledTimes(1);
    await waitFor(() => dialog.textContent?.includes(outcomeMessage));
    const alert = requiredElement<HTMLElement>(dialog, '[role="alert"]');
    expect(alert.textContent).toContain(outcomeMessage);
    expect(alert.closest("[role=\"dialog\"]")).toBe(dialog);
    expect(
      Array.from(document.body.querySelectorAll('[role="alert"]')).filter((candidate) =>
        candidate.textContent?.includes(outcomeMessage),
      ),
    ).toEqual([alert]);
    expect(dialog.textContent).toContain("Remote records");

    requiredElement<HTMLButtonElement>(
      dialog,
      '[aria-label="Close data location details"]',
    ).click();
    await waitFor(
      () => document.body.querySelector("[role=\"dialog\"].system-agenda-dialog-layer") === null,
    );
    const pageAlert = requiredElement<HTMLElement>(host, '[role="alert"]');
    expect(pageAlert.textContent).toContain(outcomeMessage);
    expect(pageAlert.closest("[role=\"dialog\"]")).toBeNull();
    openDetails(host);
    const reopenedDialog = requiredElement<HTMLDivElement>(
      host,
      "[role=\"dialog\"].system-agenda-dialog-layer",
    );
    expect(reopenedDialog.textContent).toContain(outcomeMessage);
    expect(selectExternalDomainRecordAuthority).toHaveBeenCalledTimes(1);

    requiredElement<HTMLButtonElement>(
      reopenedDialog,
      '[aria-label="Close data location details"]',
    ).click();
    const otherRow = requiredElement<HTMLTableRowElement>(
      host,
      `tr[data-authority-plugin-id="${OTHER_PLUGIN_ID}"]`,
    );
    button(otherRow, "Manage location").click();
    const otherDialog = requiredElement<HTMLDivElement>(
      host,
      "[role=\"dialog\"].system-agenda-dialog-layer",
    );
    expect(otherDialog.textContent).not.toContain(outcomeMessage);
    expect(
      Array.from(document.body.querySelectorAll('[role="alert"]')).filter((candidate) =>
        candidate.textContent?.includes(outcomeMessage),
      ),
    ).toHaveLength(1);
  });

  test.each([
    "connection_required",
    "connection_unavailable",
    "credential_required",
  ])("offers generic connection recovery for %s", async (blockerCode) => {
    const onOpenConnections = vi.fn();
    const host = mount(
      operations({
        listDomainRecordAuthorities: vi.fn().mockResolvedValue({
          authorities: [authority({
            remoteReady: false,
            remoteBlockers: [blockerCode],
          })],
        }),
      }),
      { onOpenConnections },
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    openMode(document.body, "external_provider");
    await waitFor(() => document.body.textContent?.includes("Open connections"));
    button(document.body, "Open connections").click();

    expect(onOpenConnections).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain("Open module settings");
  });

  test("opens settings for the exact declaring module", async () => {
    const onOpenModuleSettings = vi.fn();
    const host = mount(
      operations({
        listDomainRecordAuthorities: vi.fn().mockResolvedValue({
          authorities: [authority({
            remoteReady: false,
            remoteBlockers: ["settings_required"],
          })],
        }),
      }),
      { onOpenModuleSettings },
    );

    await waitFor(() => document.body.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    openMode(document.body, "external_provider");
    await waitFor(() => document.body.textContent?.includes("Open module settings"));
    button(document.body, "Open module settings").click();

    expect(onOpenModuleSettings).toHaveBeenCalledWith(PLUGIN_ID);
    expect(document.body.textContent).not.toContain("Open connections");
  });

  test("searches module names and record types with a plain count below the table", async () => {
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({
      authorities: [authority(), authority({ pluginId: OTHER_PLUGIN_ID })],
    }) }), { moduleName: id => id === PLUGIN_ID ? "Example Records" : "Personal Notes" });
    await waitFor(() => host.querySelectorAll("tbody tr").length === 2);
    const count = requiredElement(host, ".domain-authority-manager__count");
    expect(count.textContent).toBe("Module data locations: 2");
    expect(host.querySelector("table")!.compareDocumentPosition(count) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const search = requiredElement<HTMLInputElement>(host, '[aria-label="Search module data locations"]');
    search.value = "personal"; search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.querySelectorAll("tbody tr")).toHaveLength(1);
    expect(host.querySelector("table")?.textContent).toContain("Personal Notes");
    expect(count.textContent).toBe("Module data locations: 1 of 2");
    search.value = "example.record.v1"; search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.querySelectorAll("tbody tr")).toHaveLength(2);
    search.value = "no matching module"; search.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.textContent).toContain("No modules match your search");
  });

  test("uses the shared facts grid and keyboard-operable accordions for technical details", async () => {
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [authority()] }) }));
    await waitFor(() => host.querySelector(".domain-authority-inventory__module"));
    openDetails(host);
    const dialog = requiredElement(host, '[role="dialog"]');
    expect(dialog.querySelector('.ui-key-value-table[aria-label="Data location details"]')).not.toBeNull();
    expect(dialog.querySelector('.br-dialog-window__footer')).toBeNull();
    const technical = button(dialog, "Technical details");
    technical.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(technical.getAttribute("aria-expanded")).toBe("true");
    expect(dialog.textContent).toContain(DIGEST);
    expect(dialog.textContent).toContain("revision-1");
    const records = button(dialog, "Record types (1)");
    records.dispatchEvent(new KeyboardEvent("keydown", { key: " ", bubbles: true }));
    expect(records.getAttribute("aria-expanded")).toBe("true");
    expect(dialog.textContent).toContain("ai.branespace.example.record.v1");
    expect(dialog.querySelector("details")).toBeNull();
  });

  test("refreshes in the icon button while retaining rows and clears consent for the refreshed revision", async () => {
    const next = deferred<{ authorities: readonly DomainRecordAuthority[] }>();
    const listDomainRecordAuthorities = vi.fn<DomainRecordAuthorityOperations["listDomainRecordAuthorities"]>()
      .mockResolvedValueOnce({ authorities: [authority()] }).mockImplementationOnce(() => next.promise);
    const host = mount(operations({ listDomainRecordAuthorities }));
    await waitFor(() => host.querySelector(".domain-authority-inventory__module"));
    openDetails(host); openMode(host, "external_provider");
    requiredElement<HTMLInputElement>(host, '.domain-authority-consent input').click();
    button(host, "Close data location details").click();
    button(host, "Refresh data authority").click();
    const refresh = button(host, "Refresh data authority");
    expect(refresh.getAttribute("aria-busy")).toBe("true");
    expect(refresh.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(host.querySelector(".domain-authority-inventory__table")).not.toBeNull();
    expect(host.querySelector(".ui-loading-indicator--linear")).toBeNull();
    next.resolve({ authorities: [authority({ revision: "revision-2" })] });
    await waitFor(() => refresh.getAttribute("aria-busy") === "false");
    openDetails(host); openMode(host, "external_provider");
    expect(requiredElement<HTMLInputElement>(host, '.domain-authority-consent input').checked).toBe(false);
    expect(button(host, "Use remote records").disabled).toBe(true);
  });

  test("keeps exact-scope consent when expanding another section but clears it when the dialog closes", async () => {
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [authority()] }) }));
    await waitFor(() => host.querySelector(".domain-authority-inventory__module"));
    openDetails(host); openMode(host, "external_provider");
    requiredElement<HTMLInputElement>(host, '.domain-authority-consent input').click();
    button(host, "Technical details").click();
    expect(button(host, "Use remote records").disabled).toBe(false);
    button(host, "Close data location details").click();
    openDetails(host); openMode(host, "external_provider");
    expect(button(host, "Use remote records").disabled).toBe(true);
  });

  test("shows save progress in the selected action and blocks duplicate selection or dismissal", async () => {
    const next = deferred<DomainRecordAuthority>();
    const selectExternalDomainRecordAuthority = vi.fn(() => next.promise);
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [authority()] }), selectExternalDomainRecordAuthority }));
    await waitFor(() => host.querySelector(".domain-authority-inventory__module"));
    openDetails(host); openMode(host, "external_provider");
    requiredElement<HTMLInputElement>(host, '.domain-authority-consent input').click();
    const useRemote = button(host, "Use remote records");
    useRemote.click(); useRemote.click();
    expect(useRemote.getAttribute("aria-busy")).toBe("true");
    expect(useRemote.querySelector('.ui-async-button__spinner:not([hidden])')).not.toBeNull();
    expect(button(host, "Close data location details").disabled).toBe(true);
    expect(selectExternalDomainRecordAuthority).toHaveBeenCalledOnce();
    next.resolve(authority({ selected: "remote", revision: "revision-2" }));
    await waitFor(() => host.textContent?.includes("Remote records are now authoritative"));
    expect(button(host, "Close data location details").disabled).toBe(false);
  });

  test("does not update the UI from a late mutation after browser access is lost", async () => {
    const next = deferred<DomainRecordAuthority>();
    const [available, setAvailable] = createSignal(true);
    const selectExternalDomainRecordAuthority = vi.fn(() => next.promise);
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [authority()] }), selectExternalDomainRecordAuthority }), { available });
    await waitFor(() => host.querySelector(".domain-authority-inventory__module"));
    openDetails(host); openMode(host, "external_provider");
    requiredElement<HTMLInputElement>(host, '.domain-authority-consent input').click();
    button(host, "Use remote records").click();
    setAvailable(false);
    expect(host.querySelector('[role="dialog"]')).toBeNull();
    next.resolve(authority({ selected: "remote", revision: "revision-2" }));
    await next.promise;
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(host.querySelector(".domain-authority-inventory__table")).toBeNull();
    expect(host.textContent).toContain("Browser access unavailable");
    expect(host.textContent).not.toContain("Remote records are now authoritative");
  });

  test("shows read failures with recovery guidance and a later explicit Refresh recovers", async () => {
    const listDomainRecordAuthorities = vi.fn<DomainRecordAuthorityOperations["listDomainRecordAuthorities"]>()
      .mockRejectedValueOnce(new Error("unavailable")).mockResolvedValueOnce({ authorities: [authority()] });
    const host = mount(operations({ listDomainRecordAuthorities }));
    await waitFor(() => host.querySelector('[role="alert"]'));
    expect(host.querySelector('[role="alert"]')?.textContent).toContain("refresh before changing a location");
    button(host, "Refresh data authority").click();
    await waitFor(() => host.querySelector(".domain-authority-inventory__table"));
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });

  test("does not label an unready current remote location as healthy because another option is ready", async () => {
    const record = authority({ selected: "remote", remoteReady: false, remoteBlockers: ["connection_unavailable"] });
    const host = mount(operations({ listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [{
      ...record, modes: [...record.modes, { modeId: "second_remote", kind: "external_provider", selected: false, ready: true, blockerCodes: [] }],
    }] }) }));
    await waitFor(() => host.querySelector(".domain-authority-inventory__table"));
    const table = requiredElement(host, ".domain-authority-inventory__table");
    expect(table.textContent).toContain("Remote records");
    expect(table.textContent).toContain("Setup needed");
    expect(table.textContent).not.toContain("Ready");
  });

});

function mount(
  operations: DomainRecordAuthorityOperations,
  navigation: {
    readonly onOpenConnections?: () => void;
    readonly onOpenModuleSettings?: (pluginId: string) => void;
    readonly moduleName?: (pluginId: string) => string | undefined;
    readonly available?: () => boolean;
  } = {},
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemDomainRecordAuthoritiesPanel
          authorityAvailable={navigation.available?.() ?? true}
          operations={operations}
          refreshRevision={0}
          moduleName={navigation.moduleName}
          onOpenConnections={navigation.onOpenConnections ?? (() => undefined)}
          onOpenModuleSettings={
            navigation.onOpenModuleSettings ?? (() => undefined)
          }
        />
      ),
      host,
    ),
  );
  return document.body;
}

function operations(
  overrides: Partial<DomainRecordAuthorityOperations>,
): DomainRecordAuthorityOperations {
  return {
    listDomainRecordAuthorities: vi.fn().mockResolvedValue({ authorities: [] }),
    inspectDomainRecordAuthority: vi.fn(),
    selectExternalDomainRecordAuthority: vi.fn(),
    selectLocalDomainRecordAuthority: vi.fn(),
    ...overrides,
  };
}

function authority(options: {
  pluginId?: string;
  selected?: "local" | "remote";
  revision?: string;
  remoteReady?: boolean;
  remoteBlockers?: readonly string[];
  extraBlockedMode?: boolean;
} = {}): DomainRecordAuthority {
  const selected = options.selected ?? "local";
  const remoteReady = options.remoteReady ?? true;
  const remoteBlockers = options.remoteBlockers ?? [];
  return {
    pluginId: options.pluginId ?? PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    settingsRevision: options.revision ?? "revision-1",
    selectedModeId: selected,
    recordTypeIds: ["ai.branespace.example.record.v1"],
    disclosureCodes: [
      "remote_canonical_ownership",
      "user_owned_remote_egress",
      "remote_record_mutation",
      "no_synchronization",
      "dataset_switch",
    ],
    modes: [
      {
        modeId: "local",
        kind: "core_local",
        selected: selected === "local",
        ready: true,
        blockerCodes: [],
      },
      {
        modeId: "remote",
        kind: "external_provider",
        selected: selected === "remote",
        ready: remoteReady,
        blockerCodes: remoteBlockers,
      },
      ...(options.extraBlockedMode
        ? [
            {
              modeId: "remote_secondary",
              kind: "external_provider" as const,
              selected: false,
              ready: false,
              blockerCodes: ["settings_required"],
            },
          ]
        : []),
    ],
  };
}

function pluginLocalAuthority(): DomainRecordAuthority {
  return {
    ...authority(),
    settingsRevision: null,
    selectedModeId: "plugin.local",
    modes: [{
      modeId: "plugin.local",
      kind: "plugin_local_provider",
      selected: true,
      ready: false,
      blockerCodes: ["runtime_unavailable"],
    }],
  };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const result = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label || candidate.getAttribute("aria-label") === label,
  );
  if (!(result instanceof HTMLButtonElement)) {
    throw new Error(`Button not found: ${label}`);
  }
  return result;
}

function openDetails(root: ParentNode): void {
  button(root, "Manage location").click();
}

function requiredElement<T extends Element>(
  root: ParentNode,
  selector: string,
): T {
  const element = root.querySelector(selector);
  if (element === null) throw new Error(`Element not found: ${selector}`);
  return element as T;
}

async function waitFor(
  predicate: () => unknown,
  timeoutMs = 1_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for UI state.");
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
}

function openMode(root: ParentNode, kind: string, index = 0): void {
  const trigger = root.querySelectorAll<HTMLButtonElement>(`[data-kind="${kind}"] .br-accordion__trigger`)[index];
  if (!trigger) throw new Error(`Missing mode ${kind} ${index}`);
  if (trigger.getAttribute("aria-expanded") !== "true") trigger.click();
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
