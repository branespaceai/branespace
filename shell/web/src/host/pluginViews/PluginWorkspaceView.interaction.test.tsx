import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { PluginWorkspaceViewPane } from "./PluginWorkspaceView";

const activeDisposers: Array<() => void> = [];

describe("Installed plugin workspace view", () => {
  afterEach(() => {
    for (const dispose of activeDisposers.splice(0).reverse()) dispose();
    document.body.replaceChildren();
  });

  test("keeps consent actions outside the internally scrolling release details", () => {
    const onAuthorize = vi.fn();
    const onClose = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () => (
          <PluginWorkspaceViewPane
            instance={{
              id: "installed-view",
              view: installedViewDescriptor(),
              state: "consent",
            }}
            active
            onAuthorize={onAuthorize}
            onClose={onClose}
            onMountTarget={() => undefined}
          />
        ),
        host,
      ),
    );

    const consent = host.querySelector<HTMLElement>(".plugin-view-consent");
    const details = consent?.querySelector<HTMLElement>(
      ".plugin-view-consent__details",
    );
    const actions = consent?.querySelector<HTMLElement>(
      ".plugin-view-consent__actions",
    );
    const authorize = button(consent, "Authorize exact release and open");
    const cancel = button(consent, "Cancel");

    expect(
      host
        .querySelector(".workspace-plugin-pane")
        ?.classList.contains("workspace-plugin-pane--consent"),
    ).toBe(true);
    expect(details).not.toBeNull();
    expect(details?.querySelector(".plugin-view-consent__copy")).not.toBeNull();
    expect(details?.querySelector(".plugin-view-coordinate")).not.toBeNull();
    expect(actions).not.toBeNull();
    expect(details?.contains(actions ?? null)).toBe(false);
    expect(actions?.contains(authorize ?? null)).toBe(true);
    expect(actions?.contains(cancel ?? null)).toBe(true);

    authorize?.click();
    cancel?.click();
    expect(onAuthorize).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  test("v5 explains physical files and worker computation before opening", () => {
    const onAuthorize = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <PluginWorkspaceViewPane active
      instance={{ id: "editor", state: "consent", view: { ...installedViewDescriptor(),
        bridgeVersion: 5, placement: "workspace", fileAccess: ["open", "save", "export"], workerAccess: true,
        operationAccess: [], recordAccess: [] } }}
      onAuthorize={onAuthorize} onClose={() => undefined} onMountTarget={() => undefined} />, host));
    expect(host.textContent).toContain("Files on your computer");
    expect(host.textContent).toContain("Open a file you choose");
    expect(host.textContent).toContain("You confirm each action in Branespace");
    expect(host.textContent).toContain("saving does not add them to artifact storage");
    expect(host.textContent).toContain("Background calculations");
    expect(onAuthorize).not.toHaveBeenCalled();
  });
});

function button(
  root: ParentNode | null | undefined,
  label: string,
): HTMLButtonElement | undefined {
  return Array.from(root?.querySelectorAll<HTMLButtonElement>("button") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
}

function installedViewDescriptor(): PluginViewTypeDescriptor {
  return {
    declaringPluginId: "ai.example.records",
    pluginName: "Example records",
    pluginVersion: "1.0.0",
    viewTypeId: "example.records.view.v1",
    title: "Example records",
    description: "Browse local example records.",
    declarationDigest: `sha256:${"a".repeat(64)}`,
    manifestDigest: `sha256:${"b".repeat(64)}`,
    activationLifecycleRevision: 7,
    runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
    assets: [
      {
        role: "script",
        path: "web/example.js",
        sizeBytes: 32,
        contentDigest: `sha256:${"d".repeat(64)}`,
      },
    ],
    recordAccess: [
      {
        recordTypeId: "example.record.v1",
        declarationDigest: `sha256:${"e".repeat(64)}`,
        operations: ["query", "read", "present_create"],
      },
    ],
  };
}
