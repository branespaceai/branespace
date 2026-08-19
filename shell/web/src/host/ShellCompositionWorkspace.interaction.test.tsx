import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  AgenticHostOperations,
  AgenticViewOperations,
} from "../contracts/agentic";
import { ShellCompositionWorkspace } from "./ShellCompositionWorkspace";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const activeDisposers: Array<() => void> = [];
let bindAgenticView: ReturnType<typeof vi.fn<AgenticHostOperations["bindAgenticView"]>>;

describe("Shell contribution workspace", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => jsonResponse(runtimeProjection())),
    );
    bindAgenticView = vi.fn(() => agenticViewOperations());
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("mounts lazy independent Agentic views with keyboard tabs and close handoff", async () => {
    const { host } = renderWorkspace({ bindAgenticView });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.textContent).toContain("Module: loaded");
    const menuItem = host.querySelector<HTMLButtonElement>("[role='menuitem']");
    expect(menuItem?.textContent).toContain("Agentic");
    menuItem?.click();

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    const attributions = bindAgenticView.mock.calls.map(([value]) => value);
    expect(new Set(attributions.map((value) => value.viewId)).size).toBe(2);
    expect(attributions.every((value) => value.moduleId.endsWith(".agentic"))).toBe(
      true,
    );

    const tabs = Array.from(
      host.querySelectorAll<HTMLButtonElement>("[role='tab']"),
    );
    expect(tabs).toHaveLength(2);
    expect(tabs[1]?.getAttribute("aria-selected")).toBe("true");
    tabs[1]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    expect(tabs[0]?.getAttribute("aria-selected")).toBe("true");

    const closeButtons = Array.from(
      host.querySelectorAll<HTMLButtonElement>(".workspace-tab-close"),
    );
    closeButtons[0]?.click();
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(host.querySelector("[role='tab']")?.getAttribute("aria-selected")).toBe(
      "true",
    );
  });

  test("closes feature views in safe mode and creates a fresh view on exit", async () => {
    const { host } = renderWorkspace({ bindAgenticView });
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);

    queryButton(host, "Enter safe mode")?.click();
    await waitFor(() => host.textContent?.includes("Safe mode is active"));
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(host.textContent).toContain("Feature modules paused");

    queryButton(host, "Leave safe mode")?.click();
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Module: loaded");
  });
});

function renderWorkspace(agenticHost: AgenticHostOperations) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => <ShellCompositionWorkspace agenticHost={agenticHost} />,
    host,
  );
  const dispose = () => {
    disposeSolid();
    host.remove();
  };
  activeDisposers.push(dispose);
  return { host, dispose };
}

function agenticViewOperations(): AgenticViewOperations {
  return {
    listModelOptions: vi
      .fn<AgenticViewOperations["listModelOptions"]>()
      .mockImplementation(async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.model",
        capabilityName: "model.infer",
        providerClass: "local_process",
        dataEgressClass: "local_only",
        connectionTypeId: null,
        providerArtifactDigest: null,
        options: [
          { modelId: "local-model:latest", availability: "available" },
        ],
      })),
    submitModelOnlyRun: vi.fn(),
    listDurableModelOnlyRuns: vi.fn(async () => ({
      runs: [],
      scannedThroughSequence: 0,
      historyTruncated: false,
    })),
  };
}

function runtimeProjection() {
  return {
    started: true,
    lifecycle_error: null,
    activation_error: null,
    active_providers: [
      {
        provider_id: AGENT_PROVIDER,
        provider_plugin_id: "ai.branespace.agent",
        capability_name: "agent.run",
        risk_class: "high",
        handler_registered: true,
      },
      {
        provider_id: MODEL_PROVIDER,
        provider_plugin_id: "ai.branespace.model",
        capability_name: "model.infer",
        risk_class: "high",
        handler_registered: true,
      },
    ],
  };
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 150; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for contribution workspace state.");
}
