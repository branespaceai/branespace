import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PluginToolResultOffer } from "../../contracts/plugins/pluginViews";
import type { SandboxedPluginViewOptions } from "../pluginViews/sandboxedPluginView";
import { FeedbackVisibility } from "../../modules/spatial/filtering/feedbackVisibility";
import { feedbackControls } from "../../modules/spatial/records/feedbackControls";
import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../contracts/feedback/feedback";
import { AutomaticViewPreference } from "./automaticViewPreference";
import { ContextualPluginViewHost } from "./ContextualPluginViewHost";
import { ToolResultViewHost, type ToolResultFeedback } from "./ToolResultViewHost";
const captured = vi.hoisted(() => ({ mount: vi.fn<(owner: HTMLElement) => Promise<void>>(), controllers: [] as { options: SandboxedPluginViewOptions; dispose: ReturnType<typeof vi.fn> }[] }));
vi.mock("../pluginViews/sandboxedPluginView", () => ({ SandboxedPluginViewController: class {
  dispose = vi.fn();
  constructor(readonly options: SandboxedPluginViewOptions) { captured.controllers.push(this); }
  async mount(owner: HTMLElement) { owner.replaceChildren(document.createElement("iframe")); await captured.mount(owner); }
} }));
const digest = (char: string) => `sha256:${char.repeat(64)}`;
const offer: PluginToolResultOffer = { focusVersionId: "conversation-1@messages:1", resultId: "result-1", conversationId: "conversation-1", turnId: "turn-1", capturedAt: "2026-09-28T12:00:00Z", sourceBindingDigest: digest("a"),
  view: { bridgeVersion: 4, placement: "contextual", declaringPluginId: "example.app", pluginName: "Example", pluginVersion: "1.0.0", viewTypeId: "example.query.v1", title: "Query chart", description: "Interactive query snapshot",
    declarationDigest: digest("b"), manifestDigest: digest("c"), activationLifecycleRevision: 1, runtimeArtifactRevision: digest("d"), assets: [], recordAccess: [], operationAccess: [],
    toolResultAccess: { providerId: "example.app.query", capabilityName: "example.query", responseField: "presentation_json", contractReference: { stewardPluginId: "example.app", contractId: "example.query.v1", contractDigest: digest("e") } } } };
const cleanups: (() => void)[] = [];
beforeEach(() => { captured.controllers.length = 0; captured.mount.mockResolvedValue(undefined); document.body.replaceChildren(); localStorage.clear(); });
afterEach(() => { cleanups.splice(0).forEach(fn => fn()); vi.restoreAllMocks(); captured.mount.mockReset(); });
const settle = async () => { for (let n = 0; n < 30; n++) await Promise.resolve(); };
function setup(extra: { feedback?: ToolResultFeedback; capacity?: () => number } = {}) {
  const owner = document.createElement("section"); document.body.append(owner);
  const operations = { listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn(), listPluginViewToolResults: vi.fn(async () => [offer]), readPluginViewToolResult: vi.fn(async () => ({ schema_version: 1 })) };
  const host = new ToolResultViewHost({ owner, pluginViews: () => operations, onChanged: vi.fn(), ...extra });
  cleanups.push(() => host.dispose()); host.setConversation(offer.conversationId);
  return { host, owner, operations };
}
function click(text: string) { const button = [...document.querySelectorAll("button")].find(item => item.textContent === text); expect(button).toBeDefined(); button!.click(); }
test("opens eligible results automatically and preserves the frame on refresh", async () => {
  const { host, operations, owner } = setup(); await settle();
  const capturedAt = owner.querySelector("header time")!;
  expect(capturedAt.getAttribute("datetime")).toBe(offer.capturedAt);
  expect(capturedAt.textContent).toBe(new Date(offer.capturedAt).toLocaleString());
  expect(owner.querySelector(".contextual-view__attribution")).toBeNull();
  expect(owner.querySelector<HTMLElement>('[role="status"]')!.hidden).toBe(true);
  expect(owner.querySelector('[role="status"]')!.textContent).toBe("");
  expect(operations.readPluginViewToolResult).not.toHaveBeenCalled();

  expect(captured.controllers).toHaveLength(1);
  await captured.controllers[0]!.options.toolResult!.read(new AbortController().signal);
  expect(operations.readPluginViewToolResult).toHaveBeenCalledWith({ offer, signal: expect.any(AbortSignal) });
  const frame = document.querySelector("iframe");
  for (let i = 0; i < 10; i++) await host.refresh();
  expect(document.querySelector("iframe")).toBe(frame);
  expect(captured.mount).toHaveBeenCalledOnce();
  expect(operations.readPluginViewToolResult).toHaveBeenCalledOnce();
  operations.listPluginViewToolResults.mockResolvedValue([offer, { ...offer, resultId: "result-2" }]);
  await host.refresh(); await settle(); expect(captured.controllers).toHaveLength(2);
});
test("a changed source destroys the old gateway before automatically mounting the current offer", async () => {
  const { host, operations } = setup(); await settle();
  const old = captured.controllers[0]!;
  operations.listPluginViewToolResults.mockResolvedValue([{ ...offer, sourceBindingDigest: digest("f") }]);
  await host.refresh(); expect(old.dispose).toHaveBeenCalled(); expect(captured.controllers).toHaveLength(2);
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
});
test("turn inspection exposes only its current ordinary articles without opening or fetching them", async () => {
  const { host, operations, owner } = setup();
  await settle();
  operations.listPluginViewToolResults.mockResolvedValue([
    offer, { ...offer, resultId: "result-2", turnId: "turn-2" }, { ...offer, resultId: "result-3" },
  ]);
  await host.refresh();
  await settle();
  const articles = [...owner.querySelectorAll("article")];
  const frames = [...owner.querySelectorAll("iframe")];
  const inspect = () => host.cardsForTurn(offer.conversationId, offer.turnId);
  operations.listPluginViewToolResults.mockClear();
  expect(inspect()).toEqual([articles[0], articles[2]]);
  expect(host.cardsForTurn("elsewhere", offer.turnId)).toEqual([]);
  expect(host.cardsForTurn(offer.conversationId, "turn-2")).toEqual([articles[1]]);
  expect([...owner.querySelectorAll("iframe")]).toEqual(frames);
  expect(operations.listPluginViewToolResults).not.toHaveBeenCalled();
  expect(operations.readPluginViewToolResult).not.toHaveBeenCalled();
  articles[2]!.hidden = true;
  expect(inspect()).toEqual([articles[0]]);
  articles[0]!.setAttribute("inert", "");
  expect(inspect()).toEqual([]);
  articles[0]!.removeAttribute("inert");
  operations.listPluginViewToolResults.mockRejectedValueOnce(new Error("Cannot verify current offers"));
  await host.refresh();
  expect(inspect()).toEqual([]);
  host.invalidate();
  expect(inspect()).toEqual([]);
});
test("an operations replacement cannot expose the old card or admit a new read under its approval", async () => {
  const owner = document.createElement("div");
  const previous = { listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn(),
    listPluginViewToolResults: vi.fn(async () => [offer]), readPluginViewToolResult: vi.fn(async () => ({})) };
  let operations = previous;
  const host = new ToolResultViewHost({ owner, pluginViews: () => operations, onChanged: vi.fn() });
  cleanups.push(() => host.dispose());
  host.setConversation(offer.conversationId);
  await settle();
  const oldView = captured.controllers[0]!;
  const oldCard = host.cardsForTurn(offer.conversationId, offer.turnId)[0]!;
  operations = { ...previous, listPluginViewToolResults: vi.fn(async () => [{ ...offer, turnId: "another-turn" }]) };
  expect(host.cardsForTurn(offer.conversationId, offer.turnId)).toEqual([]);
  await expect(oldView.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
  expect(previous.readPluginViewToolResult).not.toHaveBeenCalled();
  await host.refresh();
  expect(oldView.dispose).toHaveBeenCalledOnce();
  expect(host.cardsForTurn(offer.conversationId, offer.turnId)).toEqual([]);
  expect(host.cardsForTurn(offer.conversationId, "another-turn")).toEqual([owner.querySelector("article")]);
  expect(owner.querySelector("article")).not.toBe(oldCard);
});
test("a compatible plugin update opens the same saved result once with the new chart", async () => {
  const { host, operations, owner } = setup();
  await settle();
  const old = captured.controllers[0]!;
  const updated = { ...offer, view: { ...offer.view, pluginVersion: "1.1.0",
    manifestDigest: digest("e"), runtimeArtifactRevision: digest("f"), activationLifecycleRevision: 3 } };
  operations.listPluginViewToolResults.mockResolvedValue([updated]);
  await host.refresh();
  await settle();
  const currentFrame = owner.querySelector("iframe");
  expect(currentFrame).not.toBeNull();
  await host.refresh();
  expect(owner.querySelector("iframe")).toBe(currentFrame);
  expect(old.dispose).toHaveBeenCalledOnce();
  expect(captured.controllers).toHaveLength(2);
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
  await captured.controllers[1]!.options.toolResult!.read(new AbortController().signal);
  expect(operations.readPluginViewToolResult).toHaveBeenCalledExactlyOnceWith({
    offer: updated, signal: expect.any(AbortSignal),
  });
});
test("catalog changes retire old frames and reconcile once without polling identical releases", async () => {
  const { host, operations, owner } = setup();
  await settle();
  host.setCatalog([offer.view]);
  const old = owner.querySelector("article");
  const inspect = () => host.cardsForTurn(offer.conversationId, offer.turnId);
  const next = { ...offer, view: { ...offer.view, pluginVersion: "1.1.0", manifestDigest: digest("f") } };
  operations.listPluginViewToolResults.mockClear();
  operations.listPluginViewToolResults.mockResolvedValue([next]);
  host.setCatalog([next.view]);
  expect(inspect()).toEqual([]);
  await settle();
  expect(inspect()).toEqual([owner.querySelector("article")]);
  expect(inspect()[0]).not.toBe(old);
  host.setCatalog([{ ...next.view }]);
  expect(operations.listPluginViewToolResults).toHaveBeenCalledOnce();

  let reply!: (offers: PluginToolResultOffer[]) => void;
  operations.listPluginViewToolResults.mockReturnValueOnce(new Promise(resolve => { reply = resolve; }));
  const pending = host.refresh();
  host.setCatalog([]);
  expect(inspect()).toEqual([]);
  reply([next]);
  await pending;
  expect(inspect()).toEqual([]);
  expect(owner.querySelector("iframe")).toBeNull();
  operations.listPluginViewToolResults.mockClear();
  await host.refresh();
  expect(operations.listPluginViewToolResults).not.toHaveBeenCalled();
  // Other active interfaces do not admit an old offer, even if its lookup
  // was dispatched after the retired release disappeared from the catalog.
  host.setCatalog([{ ...next.view, viewTypeId: "unrelated.context.v1" }]);
  await settle();
  expect(inspect()).toEqual([]);
  expect(operations.listPluginViewToolResults).toHaveBeenCalledOnce();
});
test("a general catalog read failure cannot erase an already verified release fence", async () => {
  const owner = document.createElement("div");
  document.body.append(owner);
  const ops = { listPluginViewTypes: vi.fn(async () => ({ schemaVersion: 1 as const, viewTypes: [offer.view] })),
    readPluginViewAsset: vi.fn(), listPluginViewToolResults: vi.fn(async () => [offer]),
    readPluginViewToolResult: vi.fn(async () => ({})) };
  const host = new ContextualPluginViewHost({ overlayOwner: owner, contextualOwner: owner,
    pluginViews: () => ops, domainRecords: () => undefined, authorities: () => undefined, onRecordsChanged: vi.fn() });
  cleanups.push(() => host.dispose());
  host.setConversation(offer.conversationId);
  await host.refreshCatalog();
  await settle();
  const inspect = () => host.cardsForTurn(offer.conversationId, offer.turnId);
  expect(inspect()).toEqual([owner.querySelector("article")]);
  ops.listPluginViewTypes.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
  await host.refreshCatalog();
  expect(inspect()).toEqual([]);
  ops.listPluginViewTypes.mockRejectedValueOnce(new Error("Catalog unavailable"));
  await host.refreshCatalog();
  host.refreshToolResults();
  await settle();
  expect(inspect()).toEqual([]);
  expect(ops.listPluginViewToolResults).toHaveBeenCalledOnce();
  expect(ops.readPluginViewToolResult).not.toHaveBeenCalled();
});
test("invalidation recreates automatic views with fresh controllers", async () => {
  const { host } = setup(); await settle();
  host.invalidate(); expect(document.querySelector("iframe")).toBeNull();
  host.setConversation(offer.conversationId); await settle();
  expect(document.querySelector("iframe")).not.toBeNull(); expect(captured.controllers).toHaveLength(2);
});
test("switching conversations during a read loads the latest conversation without another signal", async () => {
  const { host, operations } = setup(); await settle();
  const old = captured.controllers[0]!;
  let release!: (offers: PluginToolResultOffer[]) => void;
  const delayed = new Promise<PluginToolResultOffer[]>(resolve => { release = resolve; });
  operations.listPluginViewToolResults.mockReturnValueOnce(delayed);
  const pending = host.refresh();
  host.setConversation("conversation-2");
  host.setConversation("conversation-3");
  const current = { ...offer, conversationId: "conversation-3", resultId: "result-3" };
  operations.listPluginViewToolResults.mockResolvedValue([current]);
  expect(operations.listPluginViewToolResults).toHaveBeenCalledTimes(2);
  expect(document.querySelector("iframe")).toBeNull();
  release([offer]); await pending; await settle();
  expect(operations.listPluginViewToolResults).toHaveBeenCalledTimes(3);
  expect(operations.listPluginViewToolResults).toHaveBeenLastCalledWith({ conversationId: "conversation-3" });
  expect(old.dispose).toHaveBeenCalledTimes(1);
  expect(captured.controllers).toHaveLength(2);
  expect(captured.controllers[1]!.options.toolResult).toMatchObject({
    conversationId: current.conversationId, resultId: current.resultId,
  });
});
test("an unavailable source removes the frame and offers an actionable retry", async () => {
  const { host, operations } = setup(); await settle();
  operations.listPluginViewToolResults.mockRejectedValueOnce(new Error("private source detail")); await host.refresh();
  expect(document.querySelector("iframe")).toBeNull(); expect(document.body.textContent).toContain("Retry");
  expect(document.body.textContent).not.toContain("private source detail");
});

test("Close keeps a reopenable particle and fences the old frame even after reopening", async () => {
  const { host } = setup(); await settle();
  const old = captured.controllers[0]!;
  click("Close");
  expect(host.size).toBe(0); expect(host.visibleSize).toBe(1);
  expect(document.querySelector("iframe")).toBeNull(); expect(old.dispose).toHaveBeenCalledTimes(1);
  await host.refresh(); expect(document.body.textContent).toContain("Open interactive view");
  expect(captured.controllers).toHaveLength(1);
  click("Open interactive view"); await settle(); expect(captured.controllers).toHaveLength(2);
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
  old.options.onTerminated?.("disposed");
  expect(document.querySelector("iframe")).not.toBeNull();
});
test("revocation retains the card and requires consent again", async () => {
  const { host } = setup(); await settle();
  const old = captured.controllers[0]!; click("Revoke automatic view");
  expect(document.querySelector("iframe")).toBeNull(); expect(host.visibleSize).toBe(1);
  await host.refresh(); expect(document.body.textContent).toContain("Allow and open interactive view");
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
});
test("the particle menu remembers revocation across hosts and manual opening does not re-enable it", async () => {
  const first = setup(); await settle();
  first.owner.className = "spatial-enhancement";
  const trigger = first.owner.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
  trigger.focus();
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  let item: HTMLElement | undefined;
  await vi.waitFor(() => {
    item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Revoke automatic view");
    expect(item).toBeDefined();
  });
  item!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(first.host.size).toBe(0));
  expect(document.activeElement).toBe(trigger);
  first.host.dispose(); first.owner.remove();

  const second = setup(); await settle();
  expect(second.host.size).toBe(0); expect(captured.controllers).toHaveLength(1);
  click("Allow and open interactive view"); await settle();
  expect(second.host.size).toBe(1);
  expect(new AutomaticViewPreference().enabled(offer)).toBe(false);
  const frame = second.owner.querySelector("iframe");
  click("Enable automatic view"); await settle();
  expect(second.owner.querySelector("iframe")).toBe(frame);
  expect(new AutomaticViewPreference().enabled(offer)).toBe(true);
  expect(localStorage.length).toBe(0);
  second.host.dispose(); second.owner.remove();
  const third = setup(); await settle();
  expect(third.host.size).toBe(1);
});
test("opt-out is exact to the result and conversation and survives source or renderer drift", async () => {
  new AutomaticViewPreference().setEnabled(offer, false);
  const { host, operations, owner } = setup(); await settle();
  expect(host.size).toBe(0);
  operations.listPluginViewToolResults.mockResolvedValue([
    { ...offer, sourceBindingDigest: digest("f"), view: { ...offer.view, activationLifecycleRevision: 2 } },
    { ...offer, resultId: "result-2" },
  ]);
  await host.refresh(); await settle();
  const cards = owner.querySelectorAll("article");
  expect(cards[0]!.querySelector("iframe")).toBeNull();
  expect(cards[0]!.textContent).toContain("Allow and open interactive view");
  expect(cards[1]!.querySelector("iframe")).not.toBeNull();
  expect(new AutomaticViewPreference().enabled({ ...offer, conversationId: "another" })).toBe(true);
});
test("revocation fences a read already in flight and late mount completion", async () => {
  let finishMount!: () => void;
  captured.mount.mockImplementationOnce(() => new Promise(resolve => { finishMount = resolve; }));
  const { host, operations, owner } = setup(); await settle();
  let finishRead!: (value: { schema_version: number }) => void;
  operations.readPluginViewToolResult.mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve; }));
  const old = captured.controllers[0]!;
  const pendingRead = old.options.toolResult!.read(new AbortController().signal);
  const rejected = expect(pendingRead).rejects.toThrow();
  click("Revoke automatic view");
  finishRead({ schema_version: 1 }); finishMount(); await rejected; await settle();
  expect(host.size).toBe(0); expect(old.dispose).toHaveBeenCalledOnce();
  expect(owner.querySelector("iframe")).toBeNull();
  expect(owner.textContent).toContain("Allow and open interactive view");
  expect(owner.textContent).not.toContain("Query snapshot ·");
});
test("storage changes revoke an active frame from another window and disposal removes the listener", async () => {
  const { host, owner } = setup(); await settle();
  const old = captured.controllers[0]!;
  new AutomaticViewPreference().setEnabled(offer, false);
  window.dispatchEvent(new StorageEvent("storage", { key: localStorage.key(0), storageArea: localStorage }));
  expect(old.dispose).toHaveBeenCalledOnce(); expect(host.size).toBe(0);
  expect(owner.textContent).toContain("Allow and open interactive view");
  new AutomaticViewPreference().setEnabled(offer, true);
  window.dispatchEvent(new StorageEvent("storage", { key: null, storageArea: localStorage }));
  await settle(); expect(host.size).toBe(1);
  host.dispose();
  window.dispatchEvent(new StorageEvent("storage", { key: null, storageArea: localStorage }));
  expect(captured.controllers).toHaveLength(2); expect(owner.children).toHaveLength(0);
});
test("a stale Revoke menu item cannot re-enable a preference changed in another window", async () => {
  const { host, owner } = setup(); await settle(); owner.className = "spatial-enhancement";
  const trigger = owner.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
  let item: HTMLElement | undefined;
  await vi.waitFor(() => {
    item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Revoke automatic view");
    expect(item).toBeDefined();
  });
  new AutomaticViewPreference().setEnabled(offer, false);
  window.dispatchEvent(new StorageEvent("storage", { key: localStorage.key(0), storageArea: localStorage }));
  expect(host.size).toBe(0);
  item!.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  await settle();
  expect(host.size).toBe(0); expect(new AutomaticViewPreference().enabled(offer)).toBe(false);
});
test("blocked browser storage falls back to manual opening and reports an unsaved choice", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  const { host, owner } = setup(); await settle(); expect(host.size).toBe(0);
  click("Allow and open interactive view"); await settle(); expect(host.size).toBe(1);
  const frame = owner.querySelector("iframe");
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("blocked"); });
  click("Enable automatic view"); await settle();
  expect(owner.querySelector("iframe")).toBe(frame);
  expect(owner.textContent).toContain("Browser could not save");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
  click("Revoke automatic view"); await settle();
  expect(host.size).toBe(0); expect(owner.textContent).toContain("Browser could not save");
  await host.refresh(); expect(host.size).toBe(0);
  expect(owner.textContent).toContain("Allow and open interactive view");
});
test("unchanged offers keep their feedback controls idle until an assessment changes", async () => {
  const refresh = vi.fn();
  const feedback: ToolResultFeedback = {
    controls: () => {
      const controls = document.createElement("span");
      controls.addEventListener("feedbackrefresh", refresh);
      return controls;
    },
    subjectsChanged: vi.fn(), suppresses: () => false, allowsAutomaticOpen: () => true,
  };
  const { host } = setup({ feedback });
  await settle();
  for (let i = 0; i < 10; i++) await host.refresh();
  expect(refresh).not.toHaveBeenCalled();
  host.refreshAssessments();
  expect(refresh).toHaveBeenCalledOnce();
});
test("automatic opening waits for known feedback and does not mount strongly rejected results", async () => {
  let known = false, suppressed = false;
  const feedback: ToolResultFeedback = {
    controls: () => document.createElement("span"), subjectsChanged: vi.fn(),
    suppresses: () => suppressed, allowsAutomaticOpen: () => known && !suppressed,
  };
  const { host } = setup({ feedback }); await settle();
  expect(captured.controllers).toHaveLength(0);
  known = true; suppressed = true; host.refreshFeedbackVisibility(); await settle();
  expect(captured.controllers).toHaveLength(0); expect(host.visibleSize).toBe(0);
  suppressed = false; host.refreshFeedbackVisibility(); await settle();
  // Revealing a previously hidden result keeps it closed until explicit opening.
  expect(captured.controllers).toHaveLength(0);
  host.invalidate(); host.setConversation(offer.conversationId); await settle();
  expect(host.size).toBe(1);
});
test("automatic opening preserves keyboard focus and waits for shared capacity", async () => {
  const composer = document.createElement("textarea"); document.body.append(composer); composer.focus();
  let capacity = 0;
  const { host } = setup({ capacity: () => capacity }); await settle();
  expect(host.size).toBe(0); expect(document.activeElement).toBe(composer);
  capacity = 1; await host.refresh(); await settle();
  expect(host.size).toBe(1); expect(document.activeElement).toBe(composer);
  click("Close"); await host.refresh(); await settle();
  expect(host.size).toBe(0); expect(captured.controllers).toHaveLength(1);
});
test("manual opening retains a keyboard location while the frame loads and respects moving away", async () => {
  new AutomaticViewPreference().setEnabled(offer, false);
  const { owner } = setup();
  const other = document.createElement("button"); owner.after(other);
  await settle();
  let finish!: () => void;
  captured.mount.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const article = owner.querySelector("article")!;
  const open = article.querySelector<HTMLButtonElement>(".contextual-view__body button")!;
  open.focus();
  open.click();
  expect(open.isConnected).toBe(false);
  expect(article).toBe(document.activeElement);
  expect(article.getAttribute("aria-label")).toContain(offer.view.title);
  other.focus();
  finish();
  await settle();
  expect(document.activeElement).toBe(other);
});
test("a terminated frame stays failed during polling until the user retries", async () => {
  const { host } = setup(); await settle();
  captured.controllers[0]!.options.onTerminated?.("disposed");
  await host.refresh(); await settle();
  expect(host.size).toBe(0); expect(captured.controllers).toHaveLength(1);
  expect(document.body.textContent).toContain("Query view unavailable");
  click("Retry"); await settle();
  expect(host.size).toBe(1); expect(captured.controllers).toHaveLength(2);
});
test("shared feedback hides strong negatives, reveals their controls, and restores cleared results", async () => {
  const abort = new AbortController(); cleanups.push(() => abort.abort());
  const owner = document.createElement("section"); document.body.append(owner);
  let current: FeedbackAssessment | null = null;
  let subjects: readonly FeedbackSubject[] = [];
  let host: ToolResultViewHost | undefined;
  const feedback: FeedbackOperations = {
    inspectFeedback: vi.fn(async () => current),
    setFeedback: vi.fn(async command => current = { revision: command.revision + 1, direction: command.direction,
      strength: command.strength, observedTargetVersionId: command.target.versionId }),
  };
  const visibility = new FeedbackVisibility(() => {
    visibility.update(offer.conversationId, subjects); host?.refreshFeedbackVisibility();
  }, abort.signal, () => feedback);
  document.body.append(visibility.control);
  const operations = { listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn(),
    listPluginViewToolResults: vi.fn(async () => [offer]), readPluginViewToolResult: vi.fn(async () => ({})) };
  host = new ToolResultViewHost({ owner, pluginViews: () => operations, onChanged: vi.fn(), feedback: {
    controls: (subject, signal) => feedbackControls({ subject, signal, operations: () => feedback, visibility }),
    suppresses: subject => visibility.suppresses(subject),
    allowsAutomaticOpen: subject => visibility.allowsAutomaticOffer(subject),
    subjectsChanged: next => { subjects = next; visibility.update(offer.conversationId, next); },
  } });
  cleanups.push(() => host!.dispose()); host.setConversation(offer.conversationId); await settle();

  owner.querySelector<HTMLButtonElement>('[aria-label="Less useful in this conversation"]')!.click(); await settle();
  const strength = owner.querySelector<HTMLSelectElement>("select")!;
  strength.value = "3"; strength.dispatchEvent(new Event("change")); await settle();
  expect(host.visibleSize).toBe(0); expect(host.size).toBe(0); expect(visibility.control.hidden).toBe(false);
  expect(feedback.setFeedback).toHaveBeenLastCalledWith(expect.objectContaining({ direction: -1, strength: 3,
    target: { authorityId: "kernel.plugin_view_results", braneId: offer.resultId, versionId: offer.resultId } }), expect.any(AbortSignal));
  await host.refresh(); expect(host.visibleSize).toBe(0);
  visibility.control.click(); expect(host.visibleSize).toBe(1); expect(document.querySelector("iframe")).toBeNull();
  owner.querySelector<HTMLButtonElement>('[aria-label="Clear feedback"]')!.click(); await settle();
  expect(host.visibleSize).toBe(1); expect(visibility.control.hidden).toBe(true);
  click("Open interactive view"); await settle(); expect(document.querySelector("iframe")).not.toBeNull();
});

test("conversation revisions refresh feedback without remounting an open result", async () => {
  const { host, operations } = setup(); await settle();
  const frame = document.querySelector("iframe");
  operations.listPluginViewToolResults.mockResolvedValue([{ ...offer, focusVersionId: "conversation-1@messages:2" }]);
  await host.refresh(); expect(document.querySelector("iframe")).toBe(frame); expect(captured.controllers).toHaveLength(1);
});
test("compact particles do not consume the open-interface limit", async () => {
  const owner = document.createElement("section"); document.body.append(owner);
  const operations = { listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn(),
    listPluginViewToolResults: vi.fn(async () => [offer, { ...offer, resultId: "result-2" }]),
    readPluginViewToolResult: vi.fn(async () => ({})) };
  const host = new ToolResultViewHost({ owner, pluginViews: () => operations, onChanged: vi.fn(), capacity: () => 1 });
  cleanups.push(() => host.dispose()); host.setConversation(offer.conversationId); await settle();
  expect(host.visibleSize).toBe(2); expect(host.size).toBe(1);
  click("Open interactive view"); await settle();

  expect(host.size).toBe(1); expect(owner.textContent).toContain("Close an open interface");
  click("Close");
  const cards = owner.querySelectorAll("article");
  cards[1]!.querySelector<HTMLButtonElement>(".contextual-view__body button")!.click(); await settle();
  expect(host.size).toBe(1); expect(host.visibleSize).toBe(2);
});
