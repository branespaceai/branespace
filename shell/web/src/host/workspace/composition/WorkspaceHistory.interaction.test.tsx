import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import type { AgentSessionCatalog, AgentSessionSummary, AgentSessionWorkspaceOperations } from "../../../contracts/agents/agentic";
import {
  agenticHost,
  agenticViewOperationsForSessions,
  bindAgenticView,
  deferred,
  openSessionOptions,
  queryButton,
  renderWorkspace,
  secondaryAgentSession,
  sessionWorkspace,
  setupWorkspaceFixtures,
  spatialAgentSession,
  waitFor,
  waitForElement,
} from "./workspaceFixtures";

describe("Shell contribution workspace", () => {
  setupWorkspaceFixtures();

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

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    await waitFor(() => bindAgenticView.mock.calls.length === 1);
    const archive = Array.from(
      openSessionOptions(host).panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.getAttribute("aria-label")?.startsWith("Archive "));

    expect(archive?.getAttribute("aria-label")).toContain("preserve its history");
    expect(document.body.textContent).not.toContain("Delete");
    archive?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));

    const archiveConfirmation = await waitForElement<HTMLElement>(document.body, '.workspace-session-action-dialog[role="alertdialog"]');
    expect(archiveConfirmation.textContent).toContain("conversation history is preserved and can be restored");
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    queryButton(archiveConfirmation, "Archive conversation")?.click();

    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes("Session archived."),
    );
    expect(document.body.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(document.body.querySelector(".workspace-archived-sessions")).toBeNull();
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledWith({
      sessionId: active.sessionId,
      signal: expect.any(AbortSignal),
    });

    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDivElement>(
      host,
      ".workspace-archive-dialog[data-expanded]",
    );
    await waitFor(
      () =>
        vi.mocked(sessionWorkspace.listAgentSessions).mock.calls.length >= 2 &&
        archiveDialog.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore and open archived session']",
        )?.disabled === false,
    );
    const restore = archiveDialog.querySelector<HTMLButtonElement>(
      "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
    );
    expect(
      archiveDialog.querySelectorAll(
        "button[aria-label^='Restore and open archived session']",
      ),
    ).toHaveLength(1);
    expect(restore?.type).toBe("button");
    expect(restore?.textContent?.trim()).toBe("Restore and open");
    expect(document.body.querySelectorAll(".agentic-workspace")).toHaveLength(0);
    expect(document.body.querySelectorAll("[role='tab']")).toHaveLength(0);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(new URL(window.location.href).searchParams.has("session")).toBe(false);
    restore?.focus();
    expect(document.activeElement).toBe(restore);
    restore?.click();

    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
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
    expect(document.body.querySelector("[role='tab']")?.textContent).toContain(
      active.title,
    );
    expect(document.activeElement).toBe(document.body.querySelector("[role='tab']"));
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      active.sessionId,
    );

    const closeRestoredView = Array.from(
      openSessionOptions(host).panel.querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ).find((button) => button.textContent?.trim() === "Close");
    closeRestoredView?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 0);
    expect(sessionWorkspace.restoreAgentSession).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.archiveAgentSession).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      document.body
        .querySelector(".workspace-toast")
        ?.textContent?.includes(
          "View closed. The durable session remains available.",
        ),
    );
  });

  test("opens archived sessions in a dedicated non-mutating restore window", async () => {
    const active = spatialAgentSession().summary;
    const archived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    const archivedInventory = deferred<AgentSessionCatalog>();
    let catalogRequestCount = 0;
    sessionWorkspace.listAgentSessions = vi.fn(async () => {
      catalogRequestCount += 1;
      return catalogRequestCount === 1
        ? { sessions: [active] }
        : archivedInventory.promise;
    });
    sessionWorkspace.createAgentSession = vi.fn();

    const onArchiveDialogClose = vi.fn();
    const { host, requestUtility } = renderWorkspace(agenticHost(), {
      onArchiveDialogClose,
    });
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);

    expect(document.body.querySelector(".workspace-archived-sessions")).toBeNull();
    requestUtility("open-archive");

    const dialog = await waitForElement<HTMLDivElement>(
      host,
      ".workspace-archive-dialog[data-expanded]",
    );
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.textContent).toContain("Archived conversations");
    expect(dialog.textContent).toContain(
      "permanently delete it from this Branespace home",
    );
    const loading = await waitForElement<HTMLElement>(
      dialog,
      ".workspace-archive-dialog__status.ui-loading-indicator",
    );
    expect(
      dialog
        .querySelector(".workspace-archive-dialog__body")
        ?.getAttribute("aria-busy"),
    ).toBe("true");
    expect(loading.getAttribute("role")).toBe("status");
    expect(loading.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(loading.textContent).toContain(
      "Refreshing archived conversations…",
    );

    archivedInventory.resolve({ sessions: [active, archived] });
    await waitFor(() => dialog.textContent?.includes(archived.title));
    expect(dialog.textContent).toContain(archived.title);
    expect(dialog.querySelector(".ui-loading-indicator")).toBeNull();
    expect(queryButton(dialog, "Restore and open")).toBeDefined();
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();

    dialog
      .querySelector<HTMLButtonElement>(
        "button[aria-label='Close archived conversations']",
      )
      ?.click();
    await waitFor(() => dialog.isConnected === false);
    expect(onArchiveDialogClose).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
  });

  test("permanently deletes only after explicit archive-window confirmation", async () => {
    const active = spatialAgentSession().summary;
    const archived: AgentSessionSummary = {
      ...secondaryAgentSession().summary,
      archived: true,
      revision: 2,
    };
    let catalog: AgentSessionSummary[] = [active, archived];
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: catalog,
    }));
    sessionWorkspace.deleteAgentSessionPermanently = vi.fn<
      AgentSessionWorkspaceOperations["deleteAgentSessionPermanently"]
    >(
      async ({ sessionId }) => {
        catalog = catalog.filter((summary) => summary.sessionId !== sessionId);
        return {
          sessionId,
          deleted: true,
          duplicate: false,
          contentCleanupPending: false,
        };
      },
    );

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const dialog = await waitForElement<HTMLDivElement>(
      host,
      ".workspace-archive-dialog[data-expanded]",
    );
    const requestDelete = await waitForElement<HTMLButtonElement>(
      dialog,
      "button[aria-label^='Delete archived session permanently']",
    );
    expect(
      queryButton(dialog, "Restore and open")?.classList.contains(
        "ui-action--primary",
      ),
    ).toBe(true);
    expect(requestDelete.classList.contains("ui-action--danger")).toBe(true);
    requestDelete.click();

    const confirmation = await waitForElement<HTMLElement>(
      document.body,
      ".workspace-archive-dialog__confirmation[role='alertdialog']",
    );
    expect(confirmation.textContent).toContain(
      `Delete “${archived.title}” permanently?`,
    );
    expect(confirmation.textContent).toContain("It cannot be undone.");
    expect(confirmation.textContent).toContain(
      "backups, and external-provider copies are not erased",
    );
    expect(sessionWorkspace.deleteAgentSessionPermanently).not.toHaveBeenCalled();

    queryButton(confirmation, "Cancel")?.click();
    expect(document.querySelector(".workspace-archive-dialog__confirmation")).toBeNull();
    expect(sessionWorkspace.deleteAgentSessionPermanently).not.toHaveBeenCalled();

    requestDelete.click();
    const confirmed = await waitForElement<HTMLElement>(
      document.body,
      ".workspace-archive-dialog__confirmation[role='alertdialog']",
    );
    const confirmDelete = queryButton(confirmed, "Delete permanently");
    expect(confirmDelete?.classList.contains("ui-action--danger")).toBe(true);
    confirmDelete?.click();

    await waitFor(
      () =>
        vi.mocked(sessionWorkspace.deleteAgentSessionPermanently).mock.calls
          .length === 1,
    );
    expect(sessionWorkspace.deleteAgentSessionPermanently).toHaveBeenCalledWith({
      sessionId: archived.sessionId,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => !dialog.textContent?.includes(archived.title));
    expect(sessionWorkspace.restoreAgentSession).not.toHaveBeenCalled();
    expect(sessionWorkspace.archiveAgentSession).not.toHaveBeenCalled();
    expect(document.body.querySelector(".workspace-toast")?.textContent).toContain(
      "permanently deleted from this Branespace home",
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

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDivElement>(
      host,
      ".workspace-archive-dialog[data-expanded]",
    );
    await waitFor(
      () =>
        archiveDialog.querySelectorAll<HTMLButtonElement>(
          `button[aria-label^='Restore and open archived session ${duplicateTitle}, ID ']`,
        ).length === 2,
    );
    const restoreButtons = Array.from(
      archiveDialog.querySelectorAll<HTMLButtonElement>(
        `button[aria-label^='Restore and open archived session ${duplicateTitle}, ID ']`,
      ),
    );

    expect(restoreButtons).toHaveLength(2);
    expect(
      new Set(restoreButtons.map((button) => button.getAttribute("aria-label")))
        .size,
    ).toBe(2);
    expect(
      archiveDialog.querySelectorAll(".workspace-archive-dialog__item"),
    ).toHaveLength(2);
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

    const { host, requestUtility } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);
    requestUtility("open-archive");
    const archiveDialog = await waitForElement<HTMLDivElement>(
      host,
      ".workspace-archive-dialog[data-expanded]",
    );
    await waitFor(
      () =>
        archiveDialog.querySelector<HTMLButtonElement>(
          "button[aria-label^='Restore and open archived session']",
        )?.disabled === false,
    );
    const restore = archiveDialog.querySelector<HTMLButtonElement>(
      "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
    );
    restore?.focus();
    restore?.click();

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
    expect(document.body.querySelectorAll("[role='tab']")).toHaveLength(1);
    expect(document.body.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(archiveDialog.isConnected).toBe(true);
    expect(document.activeElement).toBe(
      archiveDialog.querySelector(
        "button[aria-label^='Restore and open archived session Spatial durable session, ID ']",
      ),
    );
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

    const { host: _host } = renderWorkspace(agenticHost());
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 1);

    await waitFor(() => bindAgenticView.mock.calls.length === 1);
    expect(bindAgenticView).toHaveBeenCalledTimes(1);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();
    expect(document.body.querySelector("[role='tab']")?.textContent).toContain(
      active.summary.title,
    );
    expect(document.body.textContent).not.toContain("Restoring session…");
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
    await waitFor(() => document.body.querySelectorAll("[role='tab']").length === 2);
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

  test.each(["root bookmark", "conversation link"])("restores a %s after a full Shell remount without duplicating or cancelling sessions", async (entry) => {
    const firstSession = spatialAgentSession();
    const secondSession = secondaryAgentSession();
    sessionWorkspace.listAgentSessions = vi.fn(async () => ({
      sessions: [firstSession.summary, secondSession.summary],
      corpusRevision: 1,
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
      entry === "root bookmark" ? "/" : `/?session=${encodeURIComponent(secondSession.summary.sessionId)}`,
    );

    const firstProjection = renderWorkspace(agenticHost());
    await waitFor(
      () => firstProjection.host.querySelectorAll("[role='tab']").length === 2,
    );
    expect(
      firstProjection.host.querySelector("[role='tab'][aria-selected='true']")
        ?.textContent,
    ).toContain(entry === "root bookmark" ? firstSession.summary.title : secondSession.summary.title);
    expect(sessionWorkspace.createAgentSession).not.toHaveBeenCalled();

    const selectedSessionId = entry === "root bookmark" ? firstSession.summary.sessionId : secondSession.summary.sessionId;
    expect(new URL(window.location.href).searchParams.get("session")).toBe(selectedSessionId);
    firstProjection.dispose();
    expect(new URL(window.location.href).searchParams.get("session")).toBe(selectedSessionId);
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
    const restoredText = entry === "root bookmark" ? "Durable spatial lifecycle evidence." : "Durable secondary lifecycle evidence.";
    expect(new URL(window.location.href).searchParams.get("session")).toBe(
      entry === "root bookmark" ? firstSession.summary.sessionId : secondSession.summary.sessionId,
    );
    expect(reopenedProjection.host.querySelector("[role='tab'][aria-selected='true']")?.textContent)
      .toContain(entry === "root bookmark" ? firstSession.summary.title : secondSession.summary.title);
    await waitFor(() => reopenedProjection.host.textContent?.includes(restoredText) === true);
    expect(reopenedProjection.host.textContent).toContain(
      restoredText,
    );
  });
});
