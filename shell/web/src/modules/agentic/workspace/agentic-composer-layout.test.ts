import { afterEach, describe, expect, test, vi } from "vitest";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { queryButton, waitFor } from "../interactionFixtures/browser.test.fixture";
import { completedSessionTurn, completedSubmission, emptySession, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { bindComposerSizing } from "./composerSizing";
import { buildWorkspace } from "./view";

describe("Agentic UIKit composer", () => {
  test("retains actual file, profile, send, stop and approval controls", () => {
    const view = buildWorkspace("uikit-integration");
    expect(view.composer.classList.contains("br-composer")).toBe(true);
    expect(view.goal.classList.contains("br-composer__input")).toBe(true);
    expect(view.goal.id).toBe("goal-uikit-integration");
    expect(view.goal.maxLength).toBe(16_384);
    expect(view.goal.rows).toBe(2);
    expect(view.form.contains(view.goal)).toBe(true);
    expect(view.form.contains(view.attachments)).toBe(true);
    expect(view.attachments.type).toBe("file");
    expect(view.attachments.multiple).toBe(true);
    expect(view.form.querySelectorAll("select")).toHaveLength(0);
    const tools = view.attachments.closest(".agentic-composer-footer__start");
    expect(tools?.contains(view.profile.trigger)).toBe(true);
    expect(tools?.contains(view.run)).toBe(false);
    expect(view.profile.trigger.getAttribute("aria-haspopup")).toBe("true");
    expect(view.run.type).toBe("submit");
    expect(view.cancelTurn.type).toBe("button");
    expect(view.run.dataset.variant).toBe("primary");
    expect(view.runDetailsBody.contains(view.authorize)).toBe(true);
    expect(view.artifactDialog.open).toBe(false);
    view.artifactDialog.dispose();
    view.authorityDialog.dispose();
    view.profile.dispose();
  });
  test("keeps unique draft and attachment controls across multiple views", () => {
    const a = buildWorkspace("first"), b = buildWorkspace("second");
    a.goal.value = "Unsent text\n日本語";
    expect(b.goal.value).toBe("");
    expect(a.goal.id).not.toBe(b.goal.id);
    expect(a.attachments.id).not.toBe(b.attachments.id);
    expect(a.reader.contains(a.history)).toBe(true);
    expect(a.reader.contains(a.composer)).toBe(false);
    a.profile.dispose(); a.artifactDialog.dispose(); a.authorityDialog.dispose(); b.profile.dispose(); b.artifactDialog.dispose(); b.authorityDialog.dispose();
  });
});

describe("Agentic prompt sizing", () => {
  const { renderAgentic } = createWorkspaceFixture();
  const lifecycles: AbortController[] = [];
  afterEach(() => {
    lifecycles.splice(0).forEach((lifecycle) => lifecycle.abort());
    vi.restoreAllMocks();
  });

  function mockLayout(goal: HTMLTextAreaElement, height: number) {
    // jsdom has no layout engine; supply browser measurements, not a text line counter.
    goal.style.cssText = "line-height:20px;padding:6px;border:0;box-sizing:border-box";
    if (!goal.isConnected) document.body.append(goal);
    const width = vi.spyOn(goal, "clientWidth", "get").mockReturnValue(480);
    const content = vi.spyOn(goal, "scrollHeight", "get").mockReturnValue(height);
    return { width, content };
  }

  function bind(goal: HTMLTextAreaElement) {
    const lifecycle = new AbortController();
    lifecycles.push(lifecycle);
    return { resize: bindComposerSizing(goal, lifecycle.signal), lifecycle };
  }

  test("sizes an existing draft, grows up to eight lines, and shrinks back to two", () => {
    const goal = document.createElement("textarea");
    goal.value = "An existing\nthree-line\ndraft";
    const { content } = mockLayout(goal, 72);
    const { resize } = bind(goal);
    expect(goal.style.height).toBe("calc(3lh + 12px)");

    content.mockReturnValue(212);
    goal.dispatchEvent(new Event("input"));
    expect(goal.style.height).toBe("calc(8lh + 12px)");
    expect(goal.style.overflowY).toBe("auto");

    content.mockReturnValue(92);
    goal.dispatchEvent(new Event("input"));
    expect(goal.style.height).toBe("calc(4lh + 12px)");
    goal.value = "";
    content.mockReturnValue(12);
    resize();
    expect(goal.style.height).toBe("calc(2lh + 12px)");
  });

  test("remeasures soft wrapping and a revealed view, then releases resize listeners", () => {
    let observed: ResizeObserverCallback | undefined;
    const disconnect = vi.fn();
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: ResizeObserverCallback) { observed = callback; }
      observe() {}
      disconnect = disconnect;
    });
    const goal = document.createElement("textarea");
    goal.value = "One logical line that wraps as the available width changes.";
    const { width, content } = mockLayout(goal, 72);
    width.mockReturnValue(0);
    const { lifecycle } = bind(goal);
    const notify = () => observed?.([], {} as ResizeObserver);
    expect(goal.style.height).toBe("");

    width.mockReturnValue(480);
    notify();
    expect(goal.style.height).toBe("calc(3lh + 12px)");
    width.mockReturnValue(240);
    content.mockReturnValue(132);
    notify();
    expect(goal.style.height).toBe("calc(6lh + 12px)");
    goal.style.lineHeight = "30px";
    content.mockReturnValue(222);
    notify();
    expect(goal.style.height).toBe("calc(7lh + 12px)");
    goal.style.lineHeight = "20px";
    content.mockReturnValue(72);
    window.dispatchEvent(new Event("resize"));
    expect(goal.style.height).toBe("calc(3lh + 12px)");

    lifecycle.abort();
    content.mockReturnValue(212);
    goal.dispatchEvent(new Event("input"));
    window.dispatchEvent(new Event("resize"));
    expect(goal.style.height).toBe("calc(3lh + 12px)");
    expect(disconnect).toHaveBeenCalledOnce();
  });

  test("clears the expanded height when the actual workspace accepts a message", async () => {
    const { host } = await renderAgentic();
    const workspace = host.querySelector<HTMLElement>(".agentic-workspace")!;
    await waitFor(() => workspace.dataset.emptyConversation === "true");
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    const { content } = mockLayout(goal, 212);
    content.mockImplementation(() => goal.value === "" ? 12 : 212);
    goal.value = "A long message\nwith multiple lines.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(goal.style.height).toBe("calc(8lh + 12px)");
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => goal.value === "");
    expect(goal.style.height).toBe("calc(2lh + 12px)");
    expect(workspace.dataset.emptyConversation).toBe("false");
  });

  test("opens an existing conversation directly in its populated layout", async () => {
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), completedSessionTurn(["Earlier message"], completedSubmission())),
    });
    await waitFor(() => host.querySelector<HTMLElement>(".agentic-workspace")?.dataset.emptyConversation === "false");
    expect(host.textContent).toContain("Earlier message");
  });
});
