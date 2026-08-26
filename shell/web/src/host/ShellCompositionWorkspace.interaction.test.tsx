import { Show, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { FrontendModuleCatalog } from "../composition/catalog";
import type { FrontendContributionModule } from "../composition/contracts";
import { ExtensionRegistry } from "../composition/extensionRegistry";
import {
  FrontendHostRegistry,
  nativeDomHost,
} from "../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../composition/moduleRuntime";
import { PresentationRegistry } from "../composition/presentationRegistry";
import { FrontendViewManager } from "../composition/viewManager";
import type {
  AgenticHostOperations,
  AgenticViewOperations,
  AgentSessionSummary,
  AgentSessionWorkspaceOperations,
  AgentSessionView,
} from "../contracts/agentic";
import type { SpatialSemanticNeighborhood } from "../contracts/spatial";
import {
  ShellCompositionWorkspace,
  WorkspaceViewPane,
} from "./ShellCompositionWorkspace";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const SEMANTIC_NAVIGATION_TEST_DEADLINE_MS = 8_500;
const activeDisposers: Array<() => void> = [];
let bindAgenticView: ReturnType<typeof vi.fn<AgenticHostOperations["bindAgenticView"]>>;
let sessionWorkspace: AgentSessionWorkspaceOperations;

describe("Shell contribution workspace", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    window.history.replaceState({}, "", "/");
    vi.stubGlobal("confirm", vi.fn(() => true));
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => jsonResponse(runtimeProjection())),
    );
    bindAgenticView = vi.fn(() => agenticViewOperations());
    let createdCount = 0;
    sessionWorkspace = {
      waitForAgentSessionCorpusRevision: vi.fn(
        async ({ afterRevision, waitMilliseconds, signal }) => {
          if (waitMilliseconds === 0) {
            return { revision: 1, changed: afterRevision < 1 };
          }
          await waitUntilAborted(signal);
          throw new DOMException("Aborted", "AbortError");
        },
      ),
      listAgentSessions: vi.fn(async () => ({
        sessions: [spatialAgentSession().summary],
      })),
      createAgentSession: vi.fn(async () => {
        createdCount += 1;
        return {
          session: {
            ...spatialAgentSession().summary,
            sessionId: `9aaaaaaa-0000-4000-8000-${String(createdCount).padStart(12, "0")}`,
            title: `New session ${createdCount}`,
          },
          duplicate: false,
        };
      }),
      renameAgentSession: vi.fn(async ({ sessionId, title }) => ({
        session: { ...spatialAgentSession().summary, sessionId, title },
        duplicate: false,
      })),
      archiveAgentSession: vi.fn(async ({ sessionId }) => ({
        session: {
          ...spatialAgentSession().summary,
          sessionId,
          archived: true,
        },
        duplicate: false,
      })),
      restoreAgentSession: vi.fn(async ({ sessionId }) => ({
        session: { ...spatialAgentSession().summary, sessionId },
        duplicate: false,
      })),
    };
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("mounts lazy independent Agentic views with keyboard tabs and close handoff", async () => {
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.textContent).toContain("Module: loaded");
    expect(host.textContent).toContain("Spatial: unloaded");
    expect(host.querySelectorAll(".spatial-enhancement")).toHaveLength(0);

    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(host.textContent).toContain("Spatial: loaded");
    expect(host.textContent).toContain("accessible DOM fallback");
    expect(host.querySelector("[role='menuitem']")).toBeNull();
    const addView = queryButton(host, "+ View");
    expect(addView).toBeDefined();
    addView?.click();

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 2);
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
    expect(
      host.querySelector(".workspace-tab-info")?.textContent,
    ).toContain("1 durable turn");
    expect(tabs[1]?.getAttribute("aria-selected")).toBe("true");
    tabs[1]?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
    );
    expect(tabs[0]?.getAttribute("aria-selected")).toBe("true");

    const closeButtons = Array.from(
      host.querySelectorAll<HTMLButtonElement>(".workspace-tab-menu__items button"),
    ).filter(
      (button) => button.textContent?.trim() === "Close",
    );
    expect(closeButtons[0]?.getAttribute("aria-label")).toContain(
      "without archiving",
    );
    closeButtons[0]?.focus();
    expect(document.activeElement).toBe(closeButtons[0]);
    closeButtons[0]?.click();
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(window.confirm).not.toHaveBeenCalled();
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(host.querySelector("[role='tab']")?.getAttribute("aria-selected")).toBe(
      "true",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      "9aaaaaaa-0000-4000-8000-000000000001",
    );
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes(
          "View closed. The durable session remains available.",
        ),
    );
    expect(document.activeElement).toBe(host.querySelector("[role='tab']"));
    const closedToast = document.body.querySelector(".workspace-toast");
    expect(closedToast?.getAttribute("role")).toBe("status");
    const dismissToast = document.body.querySelector<HTMLButtonElement>(
      ".workspace-toast__close[aria-label='Dismiss notification']",
    );
    expect(dismissToast).not.toBeNull();
    dismissToast?.click();
    expect(document.body.querySelector(".workspace-toast")).toBeNull();

    queryButton(host, "Disable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
    expect(host.textContent).toContain("Spatial: unloaded");
  });

  test("archives durable history explicitly and restores the exact session", async () => {
    const active = spatialAgentSession().summary;
    let catalog: AgentSessionSummary[] = [active];
    sessionWorkspace.listAgentSessions = vi.fn(async ({ includeArchived } = {}) => ({
      sessions: includeArchived
        ? catalog
        : catalog.filter((summary) => !summary.archived),
    }));
    sessionWorkspace.archiveAgentSession = vi.fn(async ({ sessionId }) => {
      const archived = {
        ...active,
        sessionId,
        archived: true,
        revision: active.revision + 1,
      };
      catalog = [archived];
      return { session: archived, duplicate: false };
    });
    sessionWorkspace.restoreAgentSession = vi.fn(async ({ sessionId }) => {
      const restored = {
        ...active,
        sessionId,
        archived: false,
        revision: active.revision + 2,
      };
      catalog = [restored];
      return { session: restored, duplicate: false };
    });

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const archive = Array.from(
      host.querySelectorAll<HTMLButtonElement>(
        ".workspace-tab-menu__items button",
      ),
    ).find((button) => button.textContent?.trim() === "Archive");

    expect(archive?.getAttribute("aria-label")).toContain("preserve its history");
    expect(host.textContent).not.toContain("Delete");
    archive?.click();

    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Session archived."),
    );
    expect(window.confirm).toHaveBeenCalledWith(
      expect.stringContaining(
        "conversation history is preserved and can be restored",
      ),
    );
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(host.textContent).toContain("Archived 1");
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledWith({
      sessionId: active.sessionId,
      signal: expect.any(AbortSignal),
    });

    const archivedMenu = host.querySelector<HTMLDetailsElement>(
      ".workspace-archived-sessions",
    );
    expect(archivedMenu?.querySelector("summary")?.getAttribute("aria-label")).toBe(
      "Archived sessions, 1",
    );
    archivedMenu?.querySelector<HTMLElement>("summary")?.click();
    await waitFor(
      () =>
        vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2 &&
        archivedMenu?.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore archived session']",
        )?.disabled === false,
    );
    const restore = archivedMenu?.querySelector<HTMLButtonElement>(
      "button[aria-label^='Restore archived session Spatial durable session, ID ']",
    );
    expect(archivedMenu?.querySelectorAll("button")).toHaveLength(1);
    expect(restore?.type).toBe("button");
    expect(restore?.textContent).toContain("Restore");
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(new URL(window.location.href).searchParams.has("session")).toBe(false);
    restore?.focus();
    expect(document.activeElement).toBe(restore);
    restore?.click();

    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Session restored."),
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledWith({
      sessionId: active.sessionId,
      signal: expect.any(AbortSignal),
    });
    expect(host.textContent).toContain("Archived 0");
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.title,
    );
    expect(document.activeElement).toBe(host.querySelector("[role='tab']"));
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.sessionId,
    );
  });

  test("distinguishes duplicate archived titles and restores the selected exact identity", async () => {
    const active = spatialAgentSession();
    const duplicateTitle = "Repeated investigation";
    const firstArchived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      title: duplicateTitle,
      archived: true,
      revision: 3,
    };
    const secondArchived: AgentSessionSummary = {
      ...firstArchived,
      sessionId: "9bbbbbbb-1111-4111-8111-000000000005",
      revision: 4,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, firstArchived, secondArchived],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    sessionWorkspace.restoreAgentSession = vi.fn(async () => {
      throw new Error("Restore outcome is uncertain.");
    });

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const archivedMenu = host.querySelector<HTMLDetailsElement>(
      ".workspace-archived-sessions",
    );
    archivedMenu?.querySelector<HTMLElement>("summary")?.click();
    await waitFor(
      () =>
        archivedMenu?.querySelectorAll<HTMLButtonElement>(
          `button[aria-label^='Restore archived session ${duplicateTitle}, ID ']`,
        ).length === 2,
    );
    const restoreButtons = Array.from(
      archivedMenu?.querySelectorAll<HTMLButtonElement>(
        `button[aria-label^='Restore archived session ${duplicateTitle}, ID ']`,
      ) ?? [],
    );

    expect(restoreButtons).toHaveLength(2);
    expect(
      new Set(restoreButtons.map((button) => button.getAttribute("aria-label")))
        .size,
    ).toBe(2);
    expect(new Set(restoreButtons.map((button) => button.textContent)).size).toBe(
      2,
    );
    restoreButtons[1]?.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.restoreAgentSession).mock.calls.length === 1,
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledWith({
      sessionId: secondArchived.sessionId,
      signal: expect.any(AbortSignal),
    });
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
  });

  test("does not retry a stale restore response without exact Core confirmation", async () => {
    const active = secondaryAgentSession();
    const archivedSummary: AgentSessionSummary = {
      ...spatialAgentSession().summary,
      archived: true,
      revision: 2,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, archivedSummary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    sessionWorkspace.restoreAgentSession = vi.fn(async () => ({
      session: archivedSummary,
      duplicate: false,
    }));
    bindAgenticView.mockImplementation(() =>
      agenticViewOperationsForSessions([active, spatialAgentSession()]),
    );

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const archivedMenu = host.querySelector<HTMLDetailsElement>(
      ".workspace-archived-sessions",
    );
    const archivedToggle = archivedMenu?.querySelector<HTMLElement>("summary");
    archivedToggle?.click();
    await waitFor(
      () =>
        archivedMenu?.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore archived session']",
        )?.disabled === false,
    );
    archivedMenu
      ?.querySelector<HTMLButtonElement>(
        "button[aria-label^='Restore archived session Spatial durable session, ID ']",
      )
      ?.click();

    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("restore response was uncertain"),
    );
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(
      vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length,
    ).toBeGreaterThanOrEqual(2);
    expect(sessionWorkspace.listAgentSessions).toHaveBeenLastCalledWith({
      limit: 100,
      includeArchived: true,
      signal: expect.any(AbortSignal),
    });
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(host.textContent).toContain("Archived 1");
    expect(archivedMenu?.open).toBe(false);
    expect(document.activeElement).toBe(archivedToggle);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.summary.sessionId,
    );
  });

  test("does not restore a known archived deep link as a transient view", async () => {
    const active = spatialAgentSession();
    const archivedSummary: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [active.summary, archivedSummary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    window.history.replaceState(
      {},
      "",
      `/?session=${encodeURIComponent(archivedSummary.sessionId)}`,
    );

    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);

    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(host.textContent).not.toContain("Restoring session…");
    expect(host.textContent).toContain("Archived 1");
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.summary.sessionId,
    );
  });

  test("starts a Core-owned conversation from an assistant response and opens an editable draft", async () => {
    const { host } = renderWorkspace(agenticHost());

    const fork = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Start a new conversation from this response"]',
    );
    fork.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.createAgentSession).mock.calls.length === 1,
    );
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 2);
    const activeComposer = await waitForElement<HTMLTextAreaElement>(
      host,
      "[role='tabpanel']:not([hidden]) textarea",
    );
    expect(activeComposer.value).toBe(
      "Continue from this response:\n\nDurable spatial lifecycle evidence.",
    );
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      "9aaaaaaa-0000-4000-8000-000000000001",
    );
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("response ready in your draft"),
    );
  });

  test("rebuilds multiple browser tabs from Core after a full Shell remount without duplicating or cancelling sessions", async () => {
    const firstSession = spatialAgentSession();
    const secondSession = secondaryAgentSession();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [firstSession.summary, secondSession.summary],
    }));
    sessionWorkspace.createAgentSession = vi.fn();
    const operations = agenticViewOperationsForSessions([
      firstSession,
      secondSession,
    ]);
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${encodeURIComponent(secondSession.summary.sessionId)}`,
    );

    const firstProjection = renderWorkspace(agenticHost());
    await waitFor(
      () => firstProjection.host.querySelectorAll("[role='tab']").length === 2,
    );
    expect(
      firstProjection.host.querySelector("[role='tab'][aria-selected='true']")
        ?.textContent,
    ).toContain(secondSession.summary.title);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();

    firstProjection.dispose();
    const reopenedProjection = renderWorkspace(agenticHost());
    await waitFor(
      () => reopenedProjection.host.querySelectorAll("[role='tab']").length === 2,
    );

    expect(sessionWorkspace.listAgentSessions).toHaveBeenCalledTimes(2);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(operations.cancelAgentSessionTurn).not.toHaveBeenCalled();
    expect(reopenedProjection.host.textContent).toContain(firstSession.summary.title);
    expect(reopenedProjection.host.textContent).toContain(secondSession.summary.title);
    expect(reopenedProjection.host.textContent).toContain(
      "Durable secondary lifecycle evidence.",
    );
  });

  test("refreshes only the selected idle session whose catalog-fenced revision advances", async () => {
    const selected = spatialAgentSession();
    const other = secondaryAgentSession();
    let selectedProjection = selected;
    let catalog = [selected.summary, other.summary] as AgentSessionSummary[];
    const pendingCorpusWaits: Array<
      (observation: { revision: number; changed: boolean }) => void
    > = [];
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(
      async ({ afterRevision, waitMilliseconds, signal }) => {
        if (waitMilliseconds === 0) {
          return { revision: 1, changed: afterRevision < 1 };
        }
        return await new Promise<{ revision: number; changed: boolean }>(
          (resolve, reject) => {
            const abort = () =>
              reject(new DOMException("Aborted", "AbortError"));
            signal?.addEventListener("abort", abort, { once: true });
            pendingCorpusWaits.push((observation) => {
              signal?.removeEventListener("abort", abort);
              resolve(observation);
            });
          },
        );
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({ sessions: catalog }));
    const operations = agenticViewOperationsForSessions([selected, other]);
    operations.getAgentSession = vi.fn(async ({ sessionId }) => {
      if (sessionId === selected.summary.sessionId) return selectedProjection;
      if (sessionId === other.summary.sessionId) return other;
      throw new Error("Unknown durable test session.");
    });
    bindAgenticView.mockImplementation(() => operations);
    window.history.replaceState(
      {},
      "",
      `/?session=${encodeURIComponent(selected.summary.sessionId)}`,
    );

    renderWorkspace(agenticHost());
    const selectedReadCount = () =>
      vi
        .mocked(operations.getAgentSession!)
        .mock.calls.filter(
          ([request]) => request.sessionId === selected.summary.sessionId,
        ).length;
    await waitFor(() => selectedReadCount() === 1);
    await waitFor(() => pendingCorpusWaits.length === 1);

    catalog = [
      selected.summary,
      { ...other.summary, revision: other.summary.revision + 1 },
    ];
    pendingCorpusWaits.shift()?.({ revision: 2, changed: true });
    await waitFor(() => pendingCorpusWaits.length === 1);
    expect(selectedReadCount()).toBe(1);

    selectedProjection = {
      ...selected,
      summary: {
        ...selected.summary,
        title: "Selected session advanced",
        revision: selected.summary.revision + 1,
      },
    };
    catalog = [selectedProjection.summary, catalog[1]!];
    pendingCorpusWaits.shift()?.({ revision: 3, changed: true });
    await waitFor(() => selectedReadCount() === 2);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(selectedReadCount()).toBe(2);
  });

  test("releases the actual workspace pane before an HMR-style remount", async () => {
    let controllerNumber = 0;
    let firstDisposalStarted = false;
    let resolveFirstDisposal: (() => void) | undefined;
    const firstDisposal = new Promise<void>((resolve) => {
      resolveFirstDisposal = resolve;
    });
    const module: FrontendContributionModule = {
      apiVersion: 1,
      activate() {
        return {
          createView() {
            controllerNumber += 1;
            const exactControllerNumber = controllerNumber;
            return {
              kind: "dom",
              mount(container) {
                container.textContent = `controller ${exactControllerNumber}`;
              },
              async dispose() {
                if (exactControllerNumber === 1) {
                  firstDisposalStarted = true;
                  await firstDisposal;
                }
              },
            };
          },
          dispose() {},
        };
      },
    };
    const catalog = new FrontendModuleCatalog([
      {
        descriptor: {
          id: "ai.test.hmr",
          title: "HMR test module",
          version: "1.0.0",
          apiVersion: 1,
          trust: "bundled-trusted",
          backendPluginDependencies: [],
          views: [
            {
              id: "workspace",
              title: "Workspace",
              description: "An HMR lifecycle test workspace.",
              hostId: nativeDomHost.id,
            },
          ],
        },
        load: async () => module,
      },
    ]);
    const extensions = new ExtensionRegistry();
    const modules = new FrontendModuleRuntimeManager(
      catalog,
      extensions,
      new PresentationRegistry(),
      new LocalUiCommandRegistry(),
    );
    const hosts = new FrontendHostRegistry();
    const hostRegistration = hosts.register("ai.branespace.shell", nativeDomHost);
    const views = new FrontendViewManager(modules, hosts, extensions);
    const viewId = views.createView("ai.test.hmr", "workspace");
    const [generation, setGeneration] = createSignal<object | undefined>({});
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <Show when={generation()} keyed>
          <WorkspaceViewPane
            viewId={viewId}
            snapshot={views.snapshot()[0]}
            views={views}
          />
        </Show>
      ),
      host,
    );

    try {
      await waitFor(() => views.snapshot()[0]?.state === "mounted");
      const firstTarget = host.querySelector(".workspace-pane__mount");
      expect(firstTarget?.textContent).toBe("controller 1");

      setGeneration(undefined);
      setGeneration({});
      await waitFor(
        () => firstDisposalStarted && views.snapshot()[0]?.state === "loading",
      );

      expect(firstDisposalStarted).toBe(true);
      expect(controllerNumber).toBe(1);
      expect(views.snapshot()[0]?.state).toBe("loading");
      expect(host.querySelector(".workspace-pane__mount")).not.toBe(firstTarget);

      resolveFirstDisposal?.();
      await waitFor(() => views.snapshot()[0]?.state === "mounted");
      expect(controllerNumber).toBe(2);
      expect(host.querySelector(".workspace-pane__mount")?.textContent).toBe(
        "controller 2",
      );
    } finally {
      resolveFirstDisposal?.();
      disposeSolid();
      await views.closeAll().catch(() => undefined);
      await modules.disposeAll().catch(() => undefined);
      hostRegistration.dispose();
      host.remove();
    }
  });

  test("renames a tab through Core and keeps the browser title as a projection", async () => {
    vi.stubGlobal("prompt", vi.fn(() => "Renamed durable session"));
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll("[role='tab']").length === 1);
    const rename = Array.from(
      host.querySelectorAll<HTMLButtonElement>(".workspace-tab-menu__items button"),
    ).find((button) => button.textContent?.trim() === "Rename");

    rename?.click();

    await waitFor(
      () => vi.mocked(sessionWorkspace.renameAgentSession).mock.calls.length === 1,
    );
    expect(sessionWorkspace.renameAgentSession).toHaveBeenCalledWith({
      sessionId: spatialAgentSession().summary.sessionId,
      title: "Renamed durable session",
    });
    expect(host.querySelector("[role='tab']")?.textContent).toContain(
      "Renamed durable session",
    );
  });

  test("opens a fresh default view when the product chrome requests one", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [openViewRequest, setOpenViewRequest] = createSignal(0);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          openViewRequest={openViewRequest()}
          showViewMenu={false}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(host.querySelector(".workspace-view-menu")).toBeNull();

    setOpenViewRequest(1);
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
  });

  test("bounds a stalled create response and reconciles the durable view from Core", async () => {
    vi.useFakeTimers();
    try {
      const original = spatialAgentSession().summary;
      const reconciled = {
        ...original,
        sessionId: "9bbbbbbb-0000-4000-8000-000000000001",
        title: "Reconciled session",
        turnCount: 0,
        latestTurnId: null,
        latestTurnState: null,
        activeTurnId: null,
        activeTurnState: null,
      };
      let listCount = 0;
      sessionWorkspace.listAgentSessions = vi.fn(async () => {
        listCount += 1;
        return { sessions: listCount === 1 ? [original] : [reconciled, original] };
      });
      sessionWorkspace.createAgentSession = vi.fn<
        AgentSessionWorkspaceOperations["createAgentSession"]
      >(
        ({ signal } = {}) =>
          new Promise<never>((_resolve, reject) => {
            signal?.addEventListener(
              "abort",
              () => reject(new Error("request aborted")),
              { once: true },
            );
          }),
      );
      const { host } = renderWorkspace(agenticHost());
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      expect(host.querySelectorAll("[role='tab']")).toHaveLength(1);

      queryButton(host, "+ View")?.click();
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "Creating a view…",
      );

      await vi.advanceTimersByTimeAsync(3_000);
      await flushMicrotasks();

      expect(host.querySelectorAll("[role='tab']")).toHaveLength(2);
      expect(host.textContent).toContain("Reconciled session");
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "reconciling with Core",
      );
      expect(sessionWorkspace.createAgentSession).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("bounds a stalled archive response and removes a Core-confirmed archived view", async () => {
    vi.useFakeTimers();
    try {
      let listCount = 0;
      sessionWorkspace.listAgentSessions = vi.fn(async () => {
        listCount += 1;
        const active = spatialAgentSession().summary;
        return {
          sessions:
            listCount === 1
              ? [active]
              : [{ ...active, archived: true, revision: active.revision + 1 }],
        };
      });
      sessionWorkspace.archiveAgentSession = vi.fn<
        AgentSessionWorkspaceOperations["archiveAgentSession"]
      >(
        ({ signal }) =>
          new Promise<never>((_resolve, reject) => {
            signal?.addEventListener(
              "abort",
              () => reject(new Error("request aborted")),
              { once: true },
            );
          }),
      );
      const { host } = renderWorkspace(agenticHost());
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      const archive = Array.from(
        host.querySelectorAll<HTMLButtonElement>(
          ".workspace-tab-menu__items button",
        ),
      ).find((button) => button.textContent?.trim() === "Archive");

      archive?.click();
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "Archiving the session…",
      );

      await vi.advanceTimersByTimeAsync(3_000);
      await flushMicrotasks();

      expect(host.querySelectorAll("[role='tab']")).toHaveLength(0);
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "reconciling with Core",
      );
      expect(host.textContent).toContain("Archived 1");
      expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("explains missing command authority instead of silently ignoring + View", async () => {
    const host = document.createElement("div");
    const tabsMount = document.createElement("nav");
    document.body.append(tabsMount, host);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={undefined}
          compactControls
          tabMount={tabsMount}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      tabsMount.remove();
      host.remove();
    });

    await waitFor(() => queryButton(tabsMount, "+ View") !== undefined);
    expect(host.textContent).toContain(
      "Open Branespace from a fresh launch link to create a view.",
    );

    queryButton(tabsMount, "+ View")?.click();

    await waitFor(() =>
      document.body.querySelector(".workspace-toast")?.textContent?.includes(
        "This page is read-only. Reopen Branespace from the fresh launch link printed by the local node.",
      ),
    );
    expect(tabsMount.querySelector("[role='tab']")).toBeNull();
    expect(bindAgenticView).not.toHaveBeenCalled();
  });

  test("automatically dismisses workspace notifications after five seconds", async () => {
    vi.useFakeTimers();
    try {
      const host = document.createElement("div");
      document.body.append(host);
      const disposeSolid = render(
        () => <ShellCompositionWorkspace agenticHost={undefined} />,
        host,
      );
      activeDisposers.push(() => {
        disposeSolid();
        host.remove();
      });

      await vi.advanceTimersByTimeAsync(0);
      expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
        "This page is read-only.",
      );

      await vi.advanceTimersByTimeAsync(4_999);
      expect(document.body.querySelector(".workspace-toast")).not.toBeNull();

      await vi.advanceTimersByTimeAsync(1);
      expect(document.body.querySelector(".workspace-toast")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test("projects real tabs into product chrome and preserves the spatial canvas across semantic refreshes", async () => {
    const host = document.createElement("div");
    const tabsMount = document.createElement("nav");
    document.body.append(tabsMount, host);
    const operations = agenticViewOperations();
    bindAgenticView.mockImplementation(() => operations);
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          compactControls
          spatialEnabledByDefault
          tabMount={tabsMount}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      tabsMount.remove();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(host.querySelector("[role='tab']")).toBeNull();
    expect(tabsMount.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(tabsMount.textContent).toContain("Spatial durable session");
    const toolbarTabs = tabsMount.querySelector(".workspace-tabs");
    expect(
      toolbarTabs?.lastElementChild?.classList.contains(
        "workspace-view-menu--toolbar",
      ),
    ).toBe(true);
    const tabWrap = tabsMount.querySelector(".workspace-tab-wrap");
    expect(
      tabWrap?.firstElementChild?.classList.contains("workspace-tab-menu"),
    ).toBe(true);
    expect(tabWrap?.querySelector(".workspace-tab__icon")).toBeNull();
    expect(toolbarTabs?.textContent).toContain("+ View");
    expect(host.textContent).toContain("Spatial: loaded");

    const field = host.querySelector<HTMLElement>(".spatial-field");
    expect(field).not.toBeNull();
    await waitFor(() => field?.querySelectorAll(".spatial-card").length === 2);
    const initialUserCard = field?.querySelector<HTMLElement>(
      ".spatial-card--user",
    );
    const initialAssistantCard = field?.querySelector<HTMLElement>(
      ".spatial-card--assistant",
    );
    const canvas = document.createElement("canvas");
    canvas.className = "spatial-three-canvas";
    field?.prepend(canvas);
    queryButton(host, "Refresh")?.click();
    await waitFor(
      () =>
        vi.mocked(operations.getAgentSession!).mock.calls.length >= 2,
    );
    await waitFor(() => field?.querySelectorAll(".spatial-card").length === 2);
    expect(field?.querySelectorAll(".spatial-card--user")).toHaveLength(1);
    expect(field?.querySelectorAll(".spatial-card--assistant")).toHaveLength(1);
    expect(field?.querySelectorAll(".spatial-card__header")).toHaveLength(2);
    expect(field?.querySelectorAll(".spatial-card__footer")).toHaveLength(2);
    expect(field?.querySelector(".spatial-card--user")).toBe(initialUserCard);
    expect(field?.querySelector(".spatial-card--assistant")).toBe(
      initialAssistantCard,
    );
    expect(field?.textContent).toContain("Preserve this turn across refreshes.");
    expect(field?.textContent).toContain("Durable spatial lifecycle evidence.");
    expect(canvas.isConnected).toBe(true);
    expect(field?.firstElementChild).toBe(canvas);
  });

  test("degrades retained semantic navigation on corpus-monitor loss and recovers only after a catalog fence", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    let rejectLongWait: ((reason: unknown) => void) | undefined;
    let longWaitCount = 0;
    sessionWorkspace.waitForAgentSessionCorpusRevision = vi.fn(
      async ({ afterRevision, waitMilliseconds, signal }) => {
        if (waitMilliseconds === 0) {
          return { revision: 1, changed: afterRevision < 1 };
        }
        longWaitCount += 1;
        if (longWaitCount === 1) {
          return await new Promise<never>((_, reject) => {
            rejectLongWait = reject;
          });
        }
        await waitUntilAborted(signal);
        throw new DOMException("Aborted", "AbortError");
      },
    );
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary, targetSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn(async (request) =>
      semanticNeighborhoodForSessions(
        focusSession,
        targetSession,
        request.focusSessionId,
        request.focusTurnId,
      ),
    );
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost(), {
      spatialEnabledByDefault: true,
    });

    const enhancement = await waitForElement<HTMLElement>(
      host,
      '[role="tabpanel"]:not([hidden]) .spatial-enhancement',
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    const relatedLabel = 'button[aria-label="Open related session: Related answer"]';
    expect(host.querySelector(relatedLabel)).not.toBeNull();
    await waitFor(() => rejectLongWait !== undefined);

    rejectLongWait?.(new TypeError("canonical monitor disconnected"));
    await waitFor(
      () => enhancement.dataset.semanticProjectionState === "degraded",
    );
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(true);

    await new Promise((resolve) => window.setTimeout(resolve, 1_050));
    await waitFor(
      () => vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2,
    );
    await waitFor(() => enhancement.dataset.semanticProjectionState === "current");
    expect(
      host.querySelector<HTMLButtonElement>(relatedLabel)?.disabled,
    ).toBe(false);
    expect(
      vi.mocked(operations.querySpatialSemanticNeighborhood!).mock.calls.length,
    ).toBeGreaterThanOrEqual(2);
  });

  test("fetches, renders, and focuses an exact semantic target outside the bounded transcript window", async () => {
    const focusSession = spatialAgentSession();
    const ordinaryTargetSession = secondaryAgentSession();
    const ordinaryTargetTurn = ordinaryTargetSession.turns[0]!;
    const exactTargetTurn = {
      ...ordinaryTargetTurn,
      turnId: "6bbbbbbb-0000-4000-8000-000000000006",
      submittedMessageId: "7bbbbbbb-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore an exact turn beyond the page cap."],
      outputMessageId: "8bbbbbbb-0000-4000-8000-000000000008",
      outputTextBlocks: ["Exact durable lifecycle evidence beyond page 20."],
      acceptedEventSequence: 2_501,
      latestEventSequence: 2_502,
    };
    const targetSession: AgentSessionView = {
      ...ordinaryTargetSession,
      summary: {
        ...ordinaryTargetSession.summary,
        turnCount: 2_501,
        latestTurnId: exactTargetTurn.turnId,
      },
      hasMore: true,
      nextCursor: 2_000,
    };
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ sessionId, afterSequence }) => {
      if (sessionId === focusSession.summary.sessionId) return focusSession;
      if (sessionId !== targetSession.summary.sessionId) {
        throw new Error("Unknown durable test session.");
      }
      return {
        summary: targetSession.summary,
        turns: afterSequence === undefined ? [ordinaryTargetTurn] : [],
        hasMore: true,
        nextCursor: (afterSequence ?? 0) + 100,
      };
    });
    operations.getAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async ({ sessionId, turnId }) => {
      if (
        sessionId !== targetSession.summary.sessionId ||
        turnId !== exactTargetTurn.turnId
      ) {
        throw new Error("Unknown exact durable test turn.");
      }
      return exactTargetTurn;
    });
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
      return {
        schemaId: "spatial.semantic_neighborhood.v1",
        state: "ready",
        focusSessionId,
        focusTurnId: focusTurnId ?? null,
        sourceWatermark: 12,
        providerId: "ai.branespace.spatial.local_lexical.default",
        providerPluginId: "ai.branespace.spatial.local_lexical",
        providerCapabilityName: "spatial.semantic_neighborhood.rank",
        truncated: false,
        nodes: [
          {
            braneId: focusTurn.outputMessageId!,
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: exactTargetTurn.outputMessageId!,
            sessionId: targetSession.summary.sessionId,
            turnId: exactTargetTurn.turnId,
            role: "assistant",
            title: "Related answer",
            summary: exactTargetTurn.outputTextBlocks.join(" "),
            createdAt: exactTargetTurn.updatedAt,
            sourceEventSequence: exactTargetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: exactTargetTurn.outputMessageId!,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Related answer"]',
    );
    related.click();

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 2);
    const exactMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${exactTargetTurn.outputMessageId}"]`,
    );
    await waitFor(() => document.activeElement === exactMessage);
    expect(exactMessage.dataset.spatialTurnId).toBe(exactTargetTurn.turnId);
    expect(exactMessage.classList).toContain(
      "agentic-session-message--semantic-target",
    );
    expect(
      host
        .querySelector(`[role="tabpanel"]:not([hidden])`)
        ?.contains(exactMessage),
    ).toBe(true);
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      targetSession.summary.sessionId,
    );
    expect(operations.getAgentSession).toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: targetSession.summary.sessionId }),
    );
    expect(
      vi.mocked(operations.getAgentSession!).mock.calls.filter(
        ([request]) => request.sessionId === targetSession.summary.sessionId,
      ),
    ).toHaveLength(20);
    expect(operations.getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: targetSession.summary.sessionId,
      turnId: exactTargetTurn.turnId,
      signal: expect.any(AbortSignal),
    });
  });

  test("does not acknowledge semantic navigation when the exact canonical target is absent", async () => {
    const focusSession = spatialAgentSession();
    const targetSession = secondaryAgentSession();
    const missingMessageId = "9ddddddd-0000-4000-8000-000000000001";
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [focusSession.summary],
    }));
    const operations = agenticViewOperationsForSessions([
      focusSession,
      targetSession,
    ]);
    operations.querySpatialSemanticNeighborhood = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async ({ focusSessionId, focusTurnId }) => {
      if (focusSessionId !== focusSession.summary.sessionId) {
        return {
          schemaId: "spatial.semantic_neighborhood.v1",
          state: "empty",
          focusSessionId,
          focusTurnId: focusTurnId ?? null,
          sourceWatermark: 12,
          providerId: "ai.branespace.spatial.local_lexical.default",
          providerPluginId: "ai.branespace.spatial.local_lexical",
          providerCapabilityName: "spatial.semantic_neighborhood.rank",
          truncated: false,
          nodes: [],
          edges: [],
        };
      }
      const focusTurn = focusSession.turns[0]!;
      const targetTurn = targetSession.turns[0]!;
      return {
        schemaId: "spatial.semantic_neighborhood.v1",
        state: "ready",
        focusSessionId,
        focusTurnId: focusTurnId ?? null,
        sourceWatermark: 12,
        providerId: "ai.branespace.spatial.local_lexical.default",
        providerPluginId: "ai.branespace.spatial.local_lexical",
        providerCapabilityName: "spatial.semantic_neighborhood.rank",
        truncated: false,
        nodes: [
          {
            braneId: focusTurn.outputMessageId!,
            sessionId: focusSessionId,
            turnId: focusTurn.turnId,
            role: "assistant",
            title: "Current answer",
            summary: focusTurn.outputTextBlocks.join(" "),
            createdAt: focusTurn.updatedAt,
            sourceEventSequence: focusTurn.latestEventSequence,
            isFocus: true,
          },
          {
            braneId: missingMessageId,
            sessionId: targetSession.summary.sessionId,
            turnId: targetTurn.turnId,
            role: "assistant",
            title: "Stale related answer",
            summary: targetTurn.outputTextBlocks.join(" "),
            createdAt: targetTurn.updatedAt,
            sourceEventSequence: targetTurn.latestEventSequence,
            isFocus: false,
          },
        ],
        edges: [
          {
            sourceBraneId: focusTurn.outputMessageId!,
            targetBraneId: missingMessageId,
            kind: "semantic_similarity",
            score: 0.9,
            rank: 1,
          },
        ],
      };
    });
    bindAgenticView.mockImplementation(() => operations);
    const { host } = renderWorkspace(agenticHost());

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    const related = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Open related session: Stale related answer"]',
    );

    vi.useFakeTimers();
    try {
      related.click();
      await vi.advanceTimersByTimeAsync(SEMANTIC_NAVIGATION_TEST_DEADLINE_MS);
      await flushMicrotasks();

      const failure = Array.from(
        host.querySelectorAll<HTMLElement>(".spatial-live"),
      ).find((candidate) =>
        candidate.textContent?.includes("Could not open the exact related message"),
      );
      expect(failure?.textContent).toBe(
        "Could not open the exact related message: Stale related answer.",
      );
      expect(host.textContent).not.toContain(
        "Opened related session: Stale related answer.",
      );
      expect(
        host.querySelector(".agentic-session-message--semantic-target"),
      ).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  test("closes feature views in safe mode and creates a fresh view on exit", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);

    queryButton(host, "Enter safe mode")?.click();
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Safe mode is active"),
    );
    expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(host.querySelectorAll(".spatial-enhancement")).toHaveLength(0);
    expect(host.textContent).toContain("Feature modules paused");

    queryButton(host, "Leave safe mode")?.click();
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(bindAgenticView).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Module: loaded");
    expect(host.textContent).toContain("Spatial: unloaded");
  });

  test("accepts product System-menu utility commands without duplicating workspace controls", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [request, setRequest] = createSignal<
      { id: number; command: "toggle-spatial" | "toggle-safe-mode" } | undefined
    >();
    const states: Array<{
      busy: boolean;
      safeMode: boolean;
      spatialEnabled: boolean;
    }> = [];
    const disposeSolid = render(
      () => (
        <ShellCompositionWorkspace
          agenticHost={agenticHost()}
          compactControls
          onUtilityStateChange={(state) => states.push(state)}
          utilityRequest={request()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    expect(queryButton(host, "Enable spatial")).toBeUndefined();
    expect(queryButton(host, "Enter safe mode")).toBeUndefined();

    setRequest({ id: 1, command: "toggle-spatial" });
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
    expect(states.at(-1)).toMatchObject({ spatialEnabled: true, safeMode: false });

    setRequest({ id: 2, command: "toggle-safe-mode" });
    await waitFor(() => host.textContent?.includes("Feature modules paused"));
    expect(states.at(-1)).toMatchObject({ spatialEnabled: false, safeMode: true });
  });

  test("keeps the DOM reader available when 3D acceleration is unavailable", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);
    queryButton(host, "Enable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-card").length === 2);
    expect(
      Array.from(host.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);

    const reader = host.querySelector<HTMLElement>(".agentic-reader");
    const composer = host.querySelector<HTMLElement>(".agentic-composer");
    const unavailable = queryButton(host, "Spatial unavailable");
    expect(unavailable?.disabled).toBe(true);
    expect(unavailable?.getAttribute("aria-label")).toContain(
      "3D spatial mode unavailable",
    );
    expect(unavailable?.getAttribute("aria-pressed")).toBe("false");
    unavailable?.click();
    expect(reader?.hidden).toBe(false);
    expect(reader?.inert).not.toBe(true);
    expect(composer?.hidden).toBe(false);
    expect(composer?.inert).not.toBe(true);
    expect(
      Array.from(host.querySelectorAll<HTMLButtonElement>(".spatial-card")).every(
        (card) => card.hidden,
      ),
    ).toBe(true);
    queryButton(host, "Disable spatial")?.click();
    await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
    expect(reader?.hidden).toBe(false);
    expect(reader?.inert).not.toBe(true);
    expect(composer?.hidden).toBe(false);
    expect(composer?.inert).not.toBe(true);
  });

  test("repeated spatial load and disposal does not recreate the Agentic view", async () => {
    const { host } = renderWorkspace(agenticHost());
    await waitFor(() => host.querySelectorAll(".agentic-workspace").length === 1);

    for (let cycle = 0; cycle < 5; cycle += 1) {
      queryButton(host, "Enable spatial")?.click();
      await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 1);
      const unavailable = queryButton(host, "Spatial unavailable");
      expect(unavailable?.disabled).toBe(true);
      unavailable?.click();
      expect(host.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(
        false,
      );
      queryButton(host, "Disable spatial")?.click();
      await waitFor(() => host.querySelectorAll(".spatial-enhancement").length === 0);
      expect(host.querySelectorAll(".agentic-workspace")).toHaveLength(1);
      expect(host.querySelector<HTMLElement>(".agentic-reader")?.hidden).toBe(false);
    }

    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(host.querySelectorAll(".spatial-card")).toHaveLength(0);
  });
});

function agenticHost(): AgenticHostOperations {
  return { sessionWorkspace, bindAgenticView };
}

function renderWorkspace(
  agenticHost: AgenticHostOperations,
  options: { spatialEnabledByDefault?: boolean } = {},
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <ShellCompositionWorkspace
        agenticHost={agenticHost}
        spatialEnabledByDefault={options.spatialEnabledByDefault}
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

function agenticViewOperations(): AgenticViewOperations {
  const session = spatialAgentSession();
  return {
    importLocalArtifact: vi.fn<AgenticViewOperations["importLocalArtifact"]>(),
    listModelOnlyCompositionPresets: vi
      .fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>()
      .mockResolvedValue({
      defaultPresetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      presets: [
        {
          presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          displayName: "Local model",
          agentProviderId: "ai.branespace.agent.default",
          agentProviderPluginId: "ai.branespace.agent",
          modelProviderId: "ai.branespace.model.default",
          modelProviderPluginId: "ai.branespace.model",
          modelId: "local-model:latest",
          revision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          availability: "available",
          availabilityReason: null,
        },
      ],
      }),
    inspectModelOnlyRunAuthority: vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockResolvedValue({
      operation: "inspect",
      state: "active",
      reason: "active",
      agentProviderId: "ai.branespace.agent.default",
      agentProviderPluginId: "ai.branespace.agent",
      modelProviderId: "ai.branespace.model.default",
      modelProviderPluginId: "ai.branespace.model",
      modelId: "local-model:latest",
      providerClass: "local_process",
      dataEgressClass: "local_only",
      connectionTypeId: null,
      callerPluginId: "ai.branespace.agent",
      capabilityName: "model.infer",
      riskClass: "high",
      executionProfile:
        "agent.run.single_move.conversation_history.model_only.v1",
      bindingDigest: `sha256:${"1".repeat(64)}`,
      requiredGrants: [
        {
          kind: "leaf_model",
          state: "active",
          authorityScopeSchemaId: "model.infer.authority_scope.v1",
          authorityScopeDigest: `sha256:${"2".repeat(64)}`,
        },
        {
          kind: "conversation_history",
          state: "active",
          authorityScopeSchemaId:
            "agent.run.conversation_history_egress_authority_scope.v1",
          authorityScopeDigest: `sha256:${"3".repeat(64)}`,
        },
      ],
      conjunctionActive: true,
      alreadyGranted: false,
      reactivated: false,
      grantFound: false,
      alreadyRevoked: false,
      }),
    grantModelOnlyRunAuthority: vi.fn(),
    revokeModelOnlyRunAuthority: vi.fn(),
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
    listProviderAccountModels: vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockImplementation(async (providerId) => ({
        state: "unavailable",
        reason: "model provider account catalog unavailable.",
        requestedProviderId: providerId,
        providerId: null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        models: [],
      })),
    listEmbeddingModelOptions: vi.fn(),
    submitModelOnlyRun: vi.fn(),
    listDurableModelOnlyRuns: vi.fn(async () => ({
      runs: [
        {
          jobId: "job-spatial-1",
          createdAt: "2026-08-19T10:00:00Z",
          inspectionState: "completed",
          inspectionReason: "Durable spatial lifecycle evidence.",
          agentRunInvocationId: "agent-invocation-spatial-1",
          runId: "run-spatial-1",
          moveId: "move-spatial-1",
          childModelInvocationId: "model-invocation-spatial-1",
          jobState: "completed",
          runState: "completed",
          moveState: "completed",
          relationId: "relation-spatial-1",
          outerTraceEventId: "trace-spatial-1",
          failureClosureEventId: null,
          diagnosticCount: 0,
        },
      ],
      scannedThroughSequence: 0,
      historyTruncated: false,
    })),
    listAgentSessions: vi.fn(async () => ({ sessions: [session.summary] })),
    createAgentSession: vi.fn(async () => ({
      session: session.summary,
      duplicate: false,
    })),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => ({
      turn: session.turns[0]!,
      duplicate: false,
    })),
  };
}

function agenticViewOperationsForSessions(
  sessions: readonly AgentSessionView[],
): AgenticViewOperations {
  const operations = agenticViewOperations();
  return {
    ...operations,
    listAgentSessions: vi.fn(async () => ({
      sessions: sessions.map((session) => session.summary),
    })),
    getAgentSession: vi.fn(async ({ sessionId }) => {
      const session = sessions.find(
        (candidate) => candidate.summary.sessionId === sessionId,
      );
      if (session === undefined) throw new Error("Unknown durable test session.");
      return session;
    }),
    cancelAgentSessionTurn: vi.fn(),
  };
}

function spatialAgentSession(): AgentSessionView {
  const sessionId = "1aaaaaaa-0000-4000-8000-000000000001";
  const turnId = "2aaaaaaa-0000-4000-8000-000000000002";
  const createdAt = "2026-08-19T10:00:00.000Z";
  const updatedAt = "2026-08-19T10:00:02.000Z";
  return {
    summary: {
      sessionId,
      title: "Spatial durable session",
      createdAt,
      updatedAt,
      turnCount: 1,
      latestTurnId: turnId,
      latestTurnState: "completed",
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [
      {
        turnId,
        sessionId,
        state: "completed",
        revision: 3,
        selection: {
          presetId: "preset_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          presetRevision: "rev_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
          presetDisplayName: "Local model",
          agentProviderId: AGENT_PROVIDER,
          agentProviderPluginId: "ai.branespace.agent",
          modelProviderId: MODEL_PROVIDER,
          modelProviderPluginId: "ai.branespace.model",
          modelId: "local-model:latest",
        },
        submittedMessageId: "3aaaaaaa-0000-4000-8000-000000000003",
        submittedTextBlocks: ["Preserve this turn across refreshes."],
        submittedContentError: null,
        attachments: [],
        attachmentEgressConfirmed: false,
        outputMessageId: "4aaaaaaa-0000-4000-8000-000000000004",
        outputTextBlocks: ["Durable spatial lifecycle evidence."],
        outputContentError: null,
        agentRunInvocationId: "agent-invocation-spatial-1",
        jobId: "job-spatial-1",
        runId: "run-spatial-1",
        moveId: "move-spatial-1",
        reasonCode: "completed",
        reason: "Durable spatial lifecycle evidence.",
        providerFailureCode: null,
        acceptedEventSequence: 10,
        latestEventSequence: 12,
        createdAt,
        updatedAt,
        startedAt: "2026-08-19T10:00:01.000Z",
        terminalAt: updatedAt,
      },
    ],
    hasMore: false,
    nextCursor: null,
  };
}

function secondaryAgentSession(): AgentSessionView {
  const base = spatialAgentSession();
  const sessionId = "5aaaaaaa-0000-4000-8000-000000000005";
  const turnId = "6aaaaaaa-0000-4000-8000-000000000006";
  return {
    ...base,
    summary: {
      ...base.summary,
      sessionId,
      title: "Secondary durable session",
      latestTurnId: turnId,
      revision: 2,
    },
    turns: base.turns.map((turn) => ({
      ...turn,
      sessionId,
      turnId,
      submittedMessageId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedTextBlocks: ["Restore this second session after refresh."],
      outputMessageId: "8aaaaaaa-0000-4000-8000-000000000008",
      outputTextBlocks: ["Durable secondary lifecycle evidence."],
      jobId: "job-spatial-2",
      runId: "run-spatial-2",
      moveId: "move-spatial-2",
    })),
  };
}

function semanticNeighborhoodForSessions(
  focusSession: AgentSessionView,
  targetSession: AgentSessionView,
  focusSessionId: string,
  focusTurnId: string | undefined,
): SpatialSemanticNeighborhood {
  const focusTurn = focusSession.turns[0]!;
  const targetTurn = targetSession.turns[0]!;
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "ready",
    focusSessionId,
    focusTurnId: focusTurnId ?? null,
    sourceWatermark: 12,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "spatial.semantic_neighborhood.rank",
    truncated: false,
    nodes: [
      {
        braneId: focusTurn.outputMessageId!,
        sessionId: focusSession.summary.sessionId,
        turnId: focusTurn.turnId,
        role: "assistant",
        title: "Current answer",
        summary: focusTurn.outputTextBlocks.join(" "),
        createdAt: focusTurn.updatedAt,
        sourceEventSequence: focusTurn.latestEventSequence,
        isFocus: true,
      },
      {
        braneId: targetTurn.outputMessageId!,
        sessionId: targetSession.summary.sessionId,
        turnId: targetTurn.turnId,
        role: "assistant",
        title: "Related answer",
        summary: targetTurn.outputTextBlocks.join(" "),
        createdAt: targetTurn.updatedAt,
        sourceEventSequence: targetTurn.latestEventSequence,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: focusTurn.outputMessageId!,
        targetBraneId: targetTurn.outputMessageId!,
        kind: "semantic_similarity",
        score: 0.9,
        rank: 1,
      },
    ],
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

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) throw new Error(`Missing ${selector}.`);
  return value;
}

function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

async function waitUntilAborted(signal: AbortSignal): Promise<void> {
  if (signal.aborted) return;
  await new Promise<void>((resolve) => {
    signal.addEventListener("abort", () => resolve(), { once: true });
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

async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}
