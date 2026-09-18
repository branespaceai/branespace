import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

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
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    expect(
      host.querySelector(".domain-authority-inventory__module")?.textContent,
    ).toBe("Example Records");
    expect(
      host.querySelector(".domain-authority-inventory__secondary")?.textContent,
    ).toContain(PLUGIN_ID);
    expect(host.querySelector(".system-inventory__table")).not.toBeNull();
    expect(host.textContent).toContain(
      "Data authority decides which copy of a module's records is the official one.",
    );
    openDetails(host);
    expect(
      host.querySelector(".system-agenda-dialog__header h4")?.textContent,
    ).toBe("Example Records data location");
    expect(host.textContent).toContain("Remote canonical ownership");
    expect(host.textContent).toContain("Record data leaves this device");
    expect(host.textContent).toContain("Remote records can change");
    expect(host.textContent).toContain("No synchronization or fallback");
    expect(host.textContent).toContain("Switching changes the visible dataset");
    expect(host.textContent).toContain(
      "Changing modes copies or deletes nothing",
    );

    const consent = requiredElement<HTMLInputElement>(
      host,
      '.domain-authority-consent input[type="checkbox"]',
    );
    const select = button(host, "Use remote records");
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
      host.textContent?.includes(
        "Remote records are now authoritative for this module.",
      ),
    );
    expect(host.querySelector(".domain-authority-consent")).toBeNull();
    expect(host.textContent).toContain("Current");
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    openDetails(host);
    await waitFor(() => host.textContent?.includes("Authorize the exact current"));
    const consents = host.querySelectorAll<HTMLInputElement>(
      '.domain-authority-consent input[type="checkbox"]',
    );
    expect(consents).toHaveLength(2);
    expect(consents[0]?.disabled).toBe(false);
    expect(consents[1]?.disabled).toBe(true);
    expect(button(host, "Authorize exact remote scope").disabled).toBe(true);
    expect(host.textContent).toContain("Save this module's settings first.");
    expect(host.textContent).toContain("Local records");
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    openDetails(host);
    button(host, "Use local records").click();
    await waitFor(() => selectLocalDomainRecordAuthority.mock.calls.length === 1);
    expect(selectLocalDomainRecordAuthority).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedSettingsRevision: "revision-2",
      signal: expect.any(AbortSignal),
    });
    await waitFor(() =>
      host.textContent?.includes(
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    expect(
      host.querySelector(".domain-authority-card__current")?.textContent,
    ).toBe("Plugin-local records");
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
    expect(mode.textContent).toContain("not ready on this host");
    expect(mode.textContent).toContain(
      "exact plugin-local runtime is unavailable",
    );
    expect(mode.textContent).not.toContain("remote mode owns");
    expect(mode.textContent).not.toContain("Record data leaves this device");
    expect(mode.querySelector(".domain-authority-consent")).toBeNull();
    expect(mode.querySelector("button")).toBeNull();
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    openDetails(host);
    const dialog = requiredElement<HTMLDialogElement>(
      host,
      "dialog.system-agenda-dialog-layer",
    );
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
    expect(alert.closest("dialog")).toBe(dialog);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter((candidate) =>
        candidate.textContent?.includes(outcomeMessage),
      ),
    ).toEqual([alert]);
    expect(dialog.textContent).toContain("Remote records");

    requiredElement<HTMLButtonElement>(
      dialog,
      '[aria-label="Close data location details"]',
    ).click();
    await waitFor(
      () => host.querySelector("dialog.system-agenda-dialog-layer") === null,
    );
    const pageAlert = requiredElement<HTMLElement>(host, '[role="alert"]');
    expect(pageAlert.textContent).toContain(outcomeMessage);
    expect(pageAlert.closest("dialog")).toBeNull();
    openDetails(host);
    const reopenedDialog = requiredElement<HTMLDialogElement>(
      host,
      "dialog.system-agenda-dialog-layer",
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
    const otherDialog = requiredElement<HTMLDialogElement>(
      host,
      "dialog.system-agenda-dialog-layer",
    );
    expect(otherDialog.textContent).not.toContain(outcomeMessage);
    expect(
      Array.from(host.querySelectorAll('[role="alert"]')).filter((candidate) =>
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    openDetails(host);
    await waitFor(() => host.textContent?.includes("Open connections"));
    button(host, "Open connections").click();

    expect(onOpenConnections).toHaveBeenCalledTimes(1);
    expect(host.textContent).not.toContain("Open module settings");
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

    await waitFor(() => host.textContent?.includes(PLUGIN_ID));
    openDetails(host);
    await waitFor(() => host.textContent?.includes("Open module settings"));
    button(host, "Open module settings").click();

    expect(onOpenModuleSettings).toHaveBeenCalledWith(PLUGIN_ID);
    expect(host.textContent).not.toContain("Open connections");
  });
});

function mount(
  operations: DomainRecordAuthorityOperations,
  navigation: {
    readonly onOpenConnections?: () => void;
    readonly onOpenModuleSettings?: (pluginId: string) => void;
    readonly moduleName?: (pluginId: string) => string | undefined;
  } = {},
): HTMLElement {
  const host = document.createElement("div");
  document.body.append(host);
  disposers.push(
    render(
      () => (
        <SystemDomainRecordAuthoritiesPanel
          authorityAvailable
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
  return host;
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
    (candidate) => candidate.textContent?.trim() === label,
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
