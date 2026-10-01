import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PluginToolResultOffer } from "../../contracts/plugins/pluginViews";
import type { SandboxedPluginViewOptions } from "../pluginViews/sandboxedPluginView";
import { FeedbackVisibility } from "../../modules/spatial/filtering/feedbackVisibility";
import { feedbackControls } from "../../modules/spatial/records/feedbackControls";
import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../contracts/feedback/feedback";
import { ToolResultViewHost } from "./ToolResultViewHost";
const captured = vi.hoisted(() => ({ controllers: [] as { options: SandboxedPluginViewOptions; dispose: ReturnType<typeof vi.fn> }[] }));
vi.mock("../pluginViews/sandboxedPluginView", () => ({ SandboxedPluginViewController: class {
  dispose = vi.fn();
  constructor(readonly options: SandboxedPluginViewOptions) { captured.controllers.push(this); }
  async mount(owner: HTMLElement) { owner.replaceChildren(document.createElement("iframe")); }
} }));
const digest = (char: string) => `sha256:${char.repeat(64)}`;
const offer: PluginToolResultOffer = { focusVersionId: "conversation-1@messages:1", resultId: "result-1", conversationId: "conversation-1", turnId: "turn-1", capturedAt: "2026-09-28T12:00:00Z", sourceBindingDigest: digest("a"),
  view: { bridgeVersion: 4, placement: "contextual", declaringPluginId: "example.app", pluginName: "Example", pluginVersion: "1.0.0", viewTypeId: "example.query.v1", title: "Query chart", description: "Interactive query snapshot",
    declarationDigest: digest("b"), manifestDigest: digest("c"), activationLifecycleRevision: 1, runtimeArtifactRevision: digest("d"), assets: [], recordAccess: [], operationAccess: [],
    toolResultAccess: { providerId: "example.app.query", capabilityName: "example.query", responseField: "presentation_json", contractReference: { stewardPluginId: "example.app", contractId: "example.query.v1", contractDigest: digest("e") } } } };
const cleanups: (() => void)[] = [];
beforeEach(() => { captured.controllers.length = 0; document.body.replaceChildren(); });
afterEach(() => { cleanups.splice(0).forEach(fn => fn()); vi.clearAllMocks(); });
const settle = async () => { for (let n = 0; n < 30; n++) await Promise.resolve(); };
function setup() {
  const owner = document.createElement("section"); document.body.append(owner);
  const operations = { listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn(), listPluginViewToolResults: vi.fn(async () => [offer]), readPluginViewToolResult: vi.fn(async () => ({ schema_version: 1 })) };
  const host = new ToolResultViewHost({ owner, pluginViews: () => operations, onChanged: vi.fn() });
  cleanups.push(() => host.dispose()); host.setConversation(offer.conversationId);
  return { host, owner, operations };
}
function click(text: string) { const button = [...document.querySelectorAll("button")].find(item => item.textContent === text); expect(button).toBeDefined(); button!.click(); }
test("offers independently of relevance, discloses only after consent, and preserves the frame on refresh", async () => {
  const { host, operations } = setup(); await settle();
  expect(document.body.textContent).toContain("Interactive query result available");
  expect(captured.controllers).toHaveLength(0); expect(operations.readPluginViewToolResult).not.toHaveBeenCalled();
  click("Allow and open interactive view"); await settle();
  expect(captured.controllers).toHaveLength(1);
  await captured.controllers[0]!.options.toolResult!.read(new AbortController().signal);
  expect(operations.readPluginViewToolResult).toHaveBeenCalledWith({ offer, signal: expect.any(AbortSignal) });
  const frame = document.querySelector("iframe"); await host.refresh(); expect(document.querySelector("iframe")).toBe(frame);
  operations.listPluginViewToolResults.mockResolvedValue([offer, { ...offer, resultId: "result-2" }]);
  await host.refresh(); await settle(); expect(captured.controllers).toHaveLength(2);
});
test("a changed source requires consent again and revokes access through the old gateway", async () => {
  const { host, operations } = setup(); await settle(); click("Allow and open interactive view"); await settle();
  const old = captured.controllers[0]!;
  operations.listPluginViewToolResults.mockResolvedValue([{ ...offer, sourceBindingDigest: digest("f") }]);
  await host.refresh(); expect(old.dispose).toHaveBeenCalled(); expect(captured.controllers).toHaveLength(1);
  expect(document.body.textContent).toContain("Allow and open interactive view");
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
});
test("invalidation can resume the same conversation without restoring old grants", async () => {
  const { host } = setup(); await settle(); click("Allow and open interactive view"); await settle();
  host.invalidate(); expect(document.querySelector("iframe")).toBeNull();
  host.setConversation(offer.conversationId); await settle();
  expect(document.body.textContent).toContain("Allow and open interactive view"); expect(captured.controllers).toHaveLength(1);
});
test("an unavailable source removes the frame and offers an actionable retry", async () => {
  const { host, operations } = setup(); await settle(); click("Allow and open interactive view"); await settle();
  operations.listPluginViewToolResults.mockRejectedValueOnce(new Error("private source detail")); await host.refresh();
  expect(document.querySelector("iframe")).toBeNull(); expect(document.body.textContent).toContain("Retry");
  expect(document.body.textContent).not.toContain("private source detail");
});

test("Close keeps a reopenable particle and fences the old frame even after reopening", async () => {
  const { host } = setup(); await settle(); click("Allow and open interactive view"); await settle();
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
  const { host } = setup(); await settle(); click("Allow and open interactive view"); await settle();
  const old = captured.controllers[0]!; click("Revoke access");
  expect(document.querySelector("iframe")).toBeNull(); expect(host.visibleSize).toBe(1);
  await host.refresh(); expect(document.body.textContent).toContain("Allow and open interactive view");
  await expect(old.options.toolResult!.read(new AbortController().signal)).rejects.toThrow();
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
    subjectsChanged: next => { subjects = next; visibility.update(offer.conversationId, next); },
  } });
  cleanups.push(() => host!.dispose()); host.setConversation(offer.conversationId); await settle();
  click("Allow and open interactive view"); await settle();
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
  const { host, operations } = setup(); await settle(); click("Allow and open interactive view"); await settle();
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
  expect(host.visibleSize).toBe(2); expect(host.size).toBe(0);
  click("Allow and open interactive view"); await settle();
  click("Allow and open interactive view"); await settle();
  expect(host.size).toBe(1); expect(owner.textContent).toContain("Close an open interface");
  click("Close");
  const cards = owner.querySelectorAll("article");
  cards[1]!.querySelector<HTMLButtonElement>(".contextual-view__body button")!.click(); await settle();
  expect(host.size).toBe(1); expect(host.visibleSize).toBe(2);
});
