import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../bridge/apiClient";
import type { PluginLifecycleOperations } from "../contracts/pluginLifecycle";
import type {
  PluginSettingsList,
  PluginSettingsOperations,
  PluginSettingsSnapshot,
} from "../contracts/pluginSettings";
import { SystemSurface } from "./SystemSurface";

const PLUGIN_ID = "ai.branespace.example";
const DIGEST = `sha256:${"a".repeat(64)}`;
const activeDisposers: Array<() => void> = [];
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;

describe("SystemSurface Core projection boundary", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    fetchMock = vi.fn<typeof fetch>(async (input) =>
      jsonResponse(readProjection(String(input))),
    );
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("renders backend lifecycle phases separately and profiles as inspection only", async () => {
    const { host } = renderSystem(undefined);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");

    const card = host.querySelector<HTMLElement>(".plugin-card");
    expect(card?.textContent).toContain("Example plugin");
    expect(phaseText(card, "Source")).toContain("yes");
    expect(phaseText(card, "Installed")).toContain("no");
    expect(phaseText(card, "Enabled")).toContain("unknown");
    expect(phaseText(card, "Activated")).toContain("no");
    expect(phaseText(card, "Runtime")).toContain("no");
    expect(host.textContent).toContain(
      "Restart Core after a changed enable, disable, or activation command",
    );
    const install = buttonByLabel(host, "Install");
    expect(install.disabled).toBe(true);
    expect(host.textContent).toContain("Command authority is unavailable");

    clickButton(host, "Profiles");
    expect(host.textContent).toContain("model-only.v1");
    expect(host.textContent).toContain("Agentic composition presets");
    expect(host.textContent).toContain("Capability contract profiles");

    expect(fetchMock).toHaveBeenCalledTimes(5);
    for (const [, init] of fetchMock.mock.calls) {
      expect(init).toMatchObject({ cache: "no-store", credentials: "omit" });
    }
  });

  test("sends the exact projected lifecycle identity and refreshes without retry", async () => {
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue({
        operation: "install",
        pluginId: PLUGIN_ID,
        state: "installed",
        activated: null,
        alreadyApplied: false,
        runtimeRestartRequired: false,
        failureCode: null,
        failureDetail: null,
      });
    const operations = lifecycleOperations({ installPlugin });
    const { host } = renderSystem(undefined, operations);

    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Install");

    await waitFor(() => installPlugin.mock.calls.length === 1);
    expect(installPlugin).toHaveBeenCalledWith({
      plugin: expect.objectContaining({
        pluginId: PLUGIN_ID,
        sourceVersion: "1.0.0",
        sourceManifestDigest: DIGEST,
        lifecycleVersion: null,
        lifecycleState: null,
      }),
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Install completed"));
    expect(installPlugin).toHaveBeenCalledTimes(1);
  });

  test("replaces the complete settings document against the current revision", async () => {
    const listPluginSettings = vi.fn<
      PluginSettingsOperations["listPluginSettings"]
    >().mockResolvedValue(settingsList(settingsSnapshot("revision-1", "safe")));
    const replacePluginSettings = vi.fn<
      PluginSettingsOperations["replacePluginSettings"]
    >().mockResolvedValue(settingsSnapshot("revision-2", "fast"));
    const operations = { listPluginSettings, replacePluginSettings };
    const { host } = renderSystem(operations);

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    setInputValue(editor, '{"mode":"fast","nested":{"enabled":true}}');
    clickButton(host, "Save current revision");

    await waitFor(() => replacePluginSettings.mock.calls.length === 1);
    expect(replacePluginSettings).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedRevision: "revision-1",
      settings: { mode: "fast", nested: { enabled: true } },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Settings saved"));
    expect(editor.value).toContain('"mode": "fast"');
    expect(host.textContent).toContain("revision-2");
  });

  test("refreshes a conflicting revision while preserving the draft and never auto-retries", async () => {
    const listPluginSettings = vi
      .fn<PluginSettingsOperations["listPluginSettings"]>()
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-1", "safe")))
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-2", "remote")));
    const replacePluginSettings = vi
      .fn<PluginSettingsOperations["replacePluginSettings"]>()
      .mockRejectedValueOnce(
        new ApiClientError("Core returned a revision conflict.", "http", 409),
      );
    const { host } = renderSystem({ listPluginSettings, replacePluginSettings });

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    const localDraft = '{"mode":"mine"}';
    setInputValue(editor, localDraft);
    clickButton(host, "Save current revision");

    await waitFor(() => listPluginSettings.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("newer settings revision"));
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
    expect(editor.value).toBe(localDraft);
    expect(host.textContent).toContain("revision-2");
    await Promise.resolve();
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
  });
});

function renderSystem(
  pluginSettings: PluginSettingsOperations | undefined,
  pluginLifecycle: PluginLifecycleOperations | undefined = undefined,
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <SystemSurface
        pluginLifecycle={pluginLifecycle}
        pluginSettings={pluginSettings}
      />
    ),
    host,
  );
  const dispose = () => {
    disposeSolid();
    host.remove();
  };
  activeDisposers.push(dispose);
  return { host, dispose };
}

function readProjection(path: string): unknown {
  if (path === "/api/v1/plugins") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: 1,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: 1,
      lifecycle_error: null,
      activation_error: null,
      entries: [
        {
          plugin_id: PLUGIN_ID,
          name: "Example plugin",
          version: "1.0.0",
          source_discovered: true,
          manifest_path: "/not-rendered/plugin.json",
          source_version: "1.0.0",
          source_manifest_digest: DIGEST,
          installed: false,
          lifecycle_version: null,
          lifecycle_state: null,
          enabled: null,
          activated: false,
          runtime_loaded: false,
        },
      ],
    };
  }
  if (path === "/api/v1/plugins/preflight") {
    return {
      entries: [
        {
          plugin_id: PLUGIN_ID,
          name: "Example plugin",
          lifecycle_state: "discovered",
          lifecycle_version: "1",
          preflight_state: "blocked",
          manifest_version: "1.0.0",
          manifest_path: "/not-rendered/plugin.json",
          blockers: [{ code: "not_installed", detail: "Plugin is not installed." }],
        },
      ],
    };
  }
  if (path === "/api/v1/plugins/runtime") {
    return {
      started: true,
      plugin_results: [
        {
          plugin_id: PLUGIN_ID,
          state: "skipped_not_activated",
          detail: "Plugin is not activated.",
          provider_ids: [],
          provider_handler_ids: [],
        },
      ],
    };
  }
  if (path === "/api/v1/activated-plugin-contracts") {
    return {
      activated_plugin_count: 1,
      settings_schema_count: 1,
      lifecycle_error: null,
      activation_error: null,
      settings_schemas: [
        {
          plugin_id: PLUGIN_ID,
          schema: {
            type: "object",
            properties: { mode: { type: "string" } },
            additionalProperties: false,
          },
        },
      ],
    };
  }
  if (path === "/api/v1/plugin-contracts") {
    return {
      capability_contract_catalog_structurally_valid: true,
      capability_contract_all_references_resolved: true,
      capability_contract_packages: [
        {
          source_root: "/not-rendered",
          manifest_path: "/not-rendered/contract.json",
          declared_steward_plugin_id: PLUGIN_ID,
          contract_id: "agent.run.model-only.v1",
          capability_name: "agent.run",
          contract_digest: DIGEST,
          profile_id: "model-only.v1",
          media_type: "application/json",
          semantic_profile_digest: DIGEST,
          request_schema_id: "agent.run.request.v1",
          request_schema_language: "json-schema",
          request_schema_digest: DIGEST,
          response_schema_id: "agent.run.response.v1",
          response_schema_language: "json-schema",
          response_schema_digest: DIGEST,
        },
      ],
    };
  }
  throw new Error(`Unexpected Core projection request: ${path}`);
}

function settingsList(snapshot: PluginSettingsSnapshot): PluginSettingsList {
  return { limit: 100, returnedCount: 1, snapshots: [snapshot] };
}

function settingsSnapshot(
  revision: string,
  mode: string,
): PluginSettingsSnapshot {
  return {
    pluginId: PLUGIN_ID,
    pluginVersion: "1.0.0",
    manifestDigest: DIGEST,
    revision,
    settings: { mode },
    createdAt: "2026-08-19T00:00:00Z",
    updatedAt: "2026-08-19T00:00:00Z",
  };
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function clickButton(root: ParentNode, label: string): void {
  buttonByLabel(root, label).click();
}

function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (button === undefined) {
    throw new Error(`Missing button: ${label}`);
  }
  return button;
}

function lifecycleOperations(
  overrides: Partial<PluginLifecycleOperations>,
): PluginLifecycleOperations {
  const rejected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    installPlugin: overrides.installPlugin ?? rejected,
    enablePlugin: overrides.enablePlugin ?? rejected,
    disablePlugin: overrides.disablePlugin ?? rejected,
    activatePlugin: overrides.activatePlugin ?? rejected,
  };
}

function phaseText(root: ParentNode | null, label: string): string {
  const phase = Array.from(root?.querySelectorAll(".plugin-phase") ?? []).find(
    (candidate) => candidate.textContent?.includes(label),
  );
  if (phase === undefined) {
    throw new Error(`Missing phase: ${label}`);
  }
  return phase.textContent ?? "";
}

function setInputValue(input: HTMLTextAreaElement, value: string): void {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  let element: T | null = null;
  await waitFor(() => {
    element = root.querySelector<T>(selector);
    return element !== null;
  });
  if (element === null) {
    throw new Error(`Missing element: ${selector}`);
  }
  return element;
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for System interaction state.");
}
