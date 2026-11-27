import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PluginFilePreviewOffer, PluginViewOperations } from "../../contracts/plugins/pluginViews";
import type { SandboxedPluginViewOptions } from "../pluginViews/sandboxedPluginView";
import { SpatialRecordNeighborhood } from "../../modules/spatial/records/neighborhood";
import { FilePreviewHost, FilePreviewSlot } from "./FilePreviewHost";

const mounts = vi.hoisted(() => [] as SandboxedPluginViewOptions[]);
vi.mock("../pluginViews/sandboxedPluginView", () => ({
  SandboxedPluginViewController: class {
    readonly frame = document.createElement("iframe");
    constructor(options: SandboxedPluginViewOptions) { mounts.push(options); }
    async mount(owner: HTMLElement) { owner.append(this.frame); }
    dispose() { this.frame.remove(); }
  },
}));
const view: PluginFilePreviewOffer["view"] = {
  bridgeVersion: 7, placement: "contextual", declaringPluginId: "example.scene", pluginName: "Scene",
  pluginVersion: "1.0", viewTypeId: "scene.preview.v1", title: "Scene", description: "Saved scene",
  declarationDigest: "decl", manifestDigest: "manifest", activationLifecycleRevision: 1,
  runtimeArtifactRevision: "release", assets: [], recordAccess: [], operationAccess: [],
  fileSubject: { mediaType: "application/x-scene", extensions: [".scene"], magic: "SCENE", maxBytes: 64 },
};
const turn = { id: "turn", attachments: 2, acquired: 0, text: "Saved scene description." };
const offers = (conversationId: string): PluginFilePreviewOffer[] => ["one", "two"].map(versionId => ({
  conversationId, turnId: turn.id, versionId, name: versionId + ".scene", capturedAt: "2026-11-27T09:00:00Z",
  sizeBytes: 5, sha256: "a".repeat(64), mediaType: "application/x-scene", view,
}));
const hosts: FilePreviewHost[] = [];
beforeEach(() => { localStorage.clear(); mounts.length = 0; });
afterEach(() => { for (const host of hosts.splice(0)) host.dispose(); document.body.replaceChildren(); });
function setup(slot = new FilePreviewSlot(), hasCapacity = () => true) {
  const owner = document.createElement("section");
  document.body.append(owner);
  const list = vi.fn<NonNullable<PluginViewOperations["listFilePreviews"]>>(async ({ conversationId }) => offers(conversationId));
  const ops = { listFilePreviews: list, readFilePreview: vi.fn(), listPluginViewTypes: vi.fn(), readPluginViewAsset: vi.fn() };
  const host = new FilePreviewHost({ owner, slot, operations: () => ops, hasCapacity, changed: () => {} });
  hosts.push(host);
  host.setCatalog([view]);
  return { host, list, owner, choose(index: number, face: string) {
    owner.querySelectorAll("article")[index]!.querySelector<HTMLInputElement>(`input[value="${face}"]`)!.click();
  } };
}

test("the first preview opens once, switching retires its reader, and Text survives reopening", async () => {
  const { host, list, owner, choose } = setup();
  host.setSources("conversation", [turn]);
  await vi.waitFor(() => expect(mounts).toHaveLength(1));
  const cards = owner.querySelectorAll("article");
  expect(cards[0]!.querySelector("iframe")).not.toBeNull();
  expect(cards[1]!.textContent).toContain(turn.text);
  host.setSources("conversation", [turn]); host.setCatalog([view]);
  expect(list).toHaveBeenCalledTimes(1);
  choose(1, "3d");
  expect(cards[0]!.querySelector("iframe")).toBeNull();
  expect(cards[1]!.querySelector("iframe")).not.toBeNull();
  await expect(mounts[0]!.filePreview!.read(new AbortController().signal)).rejects.toThrow();
  host.clear();
  host.setSources("conversation", [turn]);
  await vi.waitFor(() => expect(mounts).toHaveLength(3));
  expect(owner.querySelectorAll("article")[1]!.querySelector("iframe")).not.toBeNull();
  choose(1, "text");
  host.clear(); host.setSources("conversation", [turn]);
  await vi.waitFor(() => expect(owner.querySelectorAll("article")).toHaveLength(2));
  expect(owner.querySelector("iframe")).toBeNull();
  expect(mounts).toHaveLength(3);
});

test("one Shell slot spans conversations, respects remaining frame capacity and retires on release change", async () => {
  const slot = new FilePreviewSlot();
  let space = false;
  const first = setup(slot), other = setup(slot, () => space);
  first.host.setSources("a", [turn]); other.host.setSources("b", [turn]);
  await vi.waitFor(() => expect(other.owner.querySelectorAll("article")).toHaveLength(2));
  expect(document.querySelectorAll("iframe")).toHaveLength(1);
  other.choose(0, "3d");
  expect(other.owner.querySelector("iframe")).toBeNull();
  space = true;
  other.choose(0, "3d");
  expect(first.owner.querySelector("iframe")).toBeNull();
  expect(other.owner.querySelector("iframe")).not.toBeNull();
  other.host.setCatalog([]);
  expect(document.querySelector("iframe")).toBeNull();
});

test("an inactive conversation or a missing renderer cannot disclose a late offer", async () => {
  const { host, list, owner } = setup();
  let resolve!: (items: PluginFilePreviewOffer[]) => void;
  list.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  host.setSources("old", [turn]); host.setSources(undefined, []);
  expect(list.mock.calls[0]![0].signal?.aborted).toBe(true);
  resolve(offers("old")); await Promise.resolve();
  host.setCatalog([]); host.setSources("new", [turn]);
  expect(list).toHaveBeenCalledTimes(1);
  expect(owner.querySelector("article")).toBeNull();
  expect(mounts).toHaveLength(0);
});

test("the visible conversation supplies its own files without a record provider and drops an archived or deactivated preview", async () => {
  const listFilePreviews = vi.fn<NonNullable<PluginViewOperations["listFilePreviews"]>>(
    async ({ conversationId }) => offers(conversationId),
  );
  const catalog = vi.fn<PluginViewOperations["listPluginViewTypes"]>(
    async () => ({ schemaVersion: 1, viewTypes: [view] }),
  );
  const ops = { listFilePreviews, listPluginViewTypes: catalog, readFilePreview: vi.fn(), readPluginViewAsset: vi.fn() };
  let catalogRevision = 1;
  const files = document.createElement("section");
  const neighborhood = new SpatialRecordNeighborhood({ pluginViews: () => ops, catalogRevision: () => catalogRevision }, vi.fn());
  const context = { active: true, focus: { sessionId: "private", conversationRevision: 1 },
    neighborhood: null, neighborhoodFreshness: "unavailable" as const, items: [] };
  const saved = { ...context, turnFacts: [{ turnId: "turn", state: "completed" as const,
    submittedMessageBraneId: "input", outputMessageBraneId: null, modelProviderId: "model", modelProviderPluginId: "plugin",
    modelId: "model", createdAt: "2026-11-27T00:00:00Z", startedAt: null, terminalAt: null, attachmentCount: 0,
    outputArtifactCount: 0, acquiredArtifactCount: 2, providerFailureCode: null, toolActivity: [], awaitingApproval: false }] };
  try {
    neighborhood.mount(document.createElement("div"), document.createElement("aside"), files, vi.fn());
    neighborhood.sync(context);
    expect(catalog).not.toHaveBeenCalled();
    neighborhood.sync(saved);
    await vi.waitFor(() => expect(files.querySelector("iframe")).not.toBeNull());
    expect(listFilePreviews.mock.calls[0]![0]).toMatchObject({ conversationId: "private", turnIds: ["turn"] });
    neighborhood.sync({ ...saved, focus: { ...saved.focus, archived: true } });
    expect(files.querySelector("article")).toBeNull();
    neighborhood.sync(saved);
    await vi.waitFor(() => expect(files.querySelector("iframe")).not.toBeNull());
    catalog.mockResolvedValue({ schemaVersion: 1, viewTypes: [] });
    catalogRevision++;
    neighborhood.sync(saved);
    await vi.waitFor(() => expect(files.querySelector("article")).toBeNull());
  } finally {
    neighborhood.dispose();
  }
});
