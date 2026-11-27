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
  let current: PluginViewOperations | undefined = ops;
  const host = new FilePreviewHost({ owner, slot, operations: () => current, hasCapacity, changed: () => {} });
  hosts.push(host);
  host.setCatalog([view]);
  return { host, list, ops, owner, setOperations: (next?: PluginViewOperations) => { current = next; }, choose(index: number, face: string) {
    owner.querySelectorAll("article")[index]!.querySelector<HTMLInputElement>(`input[value="${face}"]`)!.click();
  } };
}

test("inspecting a turn reuses its own current file article in the selected face", async () => {
  const { host, list, ops, owner, choose } = setup();
  const [first, second] = offers("current");
  list.mockResolvedValue([first!, { ...second!, turnId: "another" }]);
  host.setSources("current", [turn, { ...turn, id: "another" }]);
  await vi.waitFor(() => expect(owner.querySelector("iframe")).not.toBeNull());
  const [one, two] = [...owner.querySelectorAll("article")];
  const frame = one!.querySelector("iframe");
  const inspect = () => host.cardsForTurn("current", turn.id);
  expect(inspect()).toEqual([one]);
  expect(one!.dataset.viewKind).toBe("file-version");
  expect(one!.querySelector("iframe")).toBe(frame);
  expect(host.cardsForTurn("elsewhere", turn.id)).toEqual([]);
  expect(host.cardsForTurn("current", "another")).toEqual([two]);
  expect(two!.querySelector("iframe")).toBeNull();
  choose(0, "text");
  expect(inspect()).toEqual([one]);
  expect(one!.querySelector("iframe")).toBeNull();
  expect(one!.querySelector<HTMLInputElement>("input[value=text]")!.checked).toBe(true);
  expect(mounts).toHaveLength(1);
  expect(list).toHaveBeenCalledTimes(1);
  expect(ops.readFilePreview).not.toHaveBeenCalled();
  one!.hidden = true;
  expect(inspect()).toEqual([]);
  one!.hidden = false;
  one!.setAttribute("inert", "");
  expect(inspect()).toEqual([]);
  one!.removeAttribute("inert");
  owner.hidden = true;
  expect(inspect()).toEqual([]);
  owner.hidden = false;
  one!.querySelector<HTMLButtonElement>('[aria-label="Close one.scene"]')!.click();
  expect(inspect()).toEqual([]);
});

test("a replacement authority must offer the file for the exact conversation, turn and renderer", async () => {
  const { host, list, ops, owner, setOperations } = setup();
  const [file] = offers("current");
  list.mockResolvedValue([file!]);
  const turns = [turn, { ...turn, id: "another" }];
  host.setSources("current", turns);
  await vi.waitFor(() => expect(mounts).toHaveLength(1));
  const first = host.cardsForTurn("current", turn.id)[0]!;
  const read = mounts[0]!.filePreview!.read;
  const replacementList = vi.fn().mockResolvedValue([
    { ...file!, conversationId: "elsewhere" }, { ...file!, turnId: "unrequested" },
    { ...file!, view: { ...view, activationLifecycleRevision: 2 } }, { ...file!, turnId: "another" },
  ]);
  setOperations({ ...ops, listFilePreviews: replacementList });
  expect(host.cardsForTurn("current", turn.id)).toEqual([]);
  await expect(read(new AbortController().signal)).rejects.toThrow();
  expect(ops.readFilePreview).not.toHaveBeenCalled();
  host.setSources("current", turns);
  await vi.waitFor(() => expect(host.cardsForTurn("current", "another")).toEqual([owner.querySelector("article")]));
  expect(replacementList).toHaveBeenCalledOnce();
  expect(first.isConnected).toBe(false);
  first.querySelector<HTMLButtonElement>('[aria-label="Close one.scene"]')!.click();
  expect(host.cardsForTurn("current", "another")).toHaveLength(1);
  expect(host.cardsForTurn("current", turn.id)).toEqual([]);
  expect(host.cardsForTurn("current", "unrequested")).toEqual([]);
  expect(mounts).toHaveLength(1);
});

test("failed file previews stay out of inspection until the user reopens the working preview", async () => {
  const { host, list, owner, choose } = setup();
  list.mockResolvedValue(offers("current").slice(0, 1));
  host.setSources("current", [turn]);
  await vi.waitFor(() => expect(mounts).toHaveLength(1));
  const article = owner.querySelector("article")!;
  mounts[0]!.onTerminated!("Preview failed.");
  expect(host.cardsForTurn("current", turn.id)).toEqual([]);
  expect(article.querySelector("iframe")).toBeNull();
  choose(0, "3d");
  await vi.waitFor(() => expect(host.cardsForTurn("current", turn.id)).toEqual([article]));
  host.setCatalog([{ ...view, activationLifecycleRevision: 2 }]);
  expect(host.cardsForTurn("current", turn.id)).toEqual([]);
  expect(article.isConnected).toBe(false);
});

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
  const reply = { id: "reply", braneId: "output", role: "assistant" as const, sourceRevision: 1,
    type: "message", title: "Reply", summary: "Saved scene", element: document.createElement("article"),
    target: { sessionId: "private", turnId: "turn", messageBraneId: "output" } };
  const input = { ...reply, id: "prompt", braneId: "input", role: "user" as const,
    target: { ...reply.target, messageBraneId: "input" } };
  const saved = { ...context, items: [input, reply], turnFacts: [{ turnId: "turn", state: "completed" as const,
    submittedMessageBraneId: "input", outputMessageBraneId: "output", modelProviderId: "model", modelProviderPluginId: "plugin",
    modelId: "model", createdAt: "2026-11-27T00:00:00Z", startedAt: null, terminalAt: null, attachmentCount: 1,
    outputArtifactCount: 0, acquiredArtifactCount: 1, providerFailureCode: null, toolActivity: [], awaitingApproval: false }] };
  try {
    neighborhood.mount(document.createElement("div"), document.createElement("aside"), files, vi.fn());
    neighborhood.sync(context);
    expect(catalog).not.toHaveBeenCalled();
    neighborhood.sync(saved);
    await vi.waitFor(() => expect(files.querySelector("iframe")).not.toBeNull());
    expect(listFilePreviews.mock.calls[0]![0]).toMatchObject({ conversationId: "private", turnIds: ["turn"] });
    expect(neighborhood.interactiveCardsFor(reply)).toEqual([...files.querySelectorAll("article")]);
    expect(neighborhood.interactiveCardsFor({ ...reply, sourceRevision: 2 })).toEqual([]);
    const attached = { versionId: "two", displayName: "two.scene", mediaType: "application/x-scene" };
    expect(neighborhood.interactiveCardsFor(input, [attached])).toEqual([files.querySelectorAll("article")[1]]);
    expect(neighborhood.interactiveCardsFor(input)).toEqual([]);
    expect(neighborhood.interactiveCardsFor(input, [{ ...attached, versionId: "unoffered" }])).toEqual([]);
    expect(neighborhood.interactiveCardsFor({ ...input, sourceRevision: 2 }, [attached])).toEqual([]);
    expect(neighborhood.interactiveCardsFor({ ...input, target: { ...input.target, turnId: "elsewhere" } }, [attached])).toEqual([]);
    expect(neighborhood.interactiveCardsFor({ ...input, target: { ...input.target, sessionId: "elsewhere" } }, [attached])).toEqual([]);
    expect(neighborhood.interactiveCardsFor({ ...reply, role: "user" }, [attached])).toEqual([]);
    expect(listFilePreviews).toHaveBeenCalledOnce();
    expect(ops.readFilePreview).not.toHaveBeenCalled();
    neighborhood.sync({ ...saved, focus: { ...saved.focus, archived: true } });
    expect(files.querySelector("article")).toBeNull();
    expect(neighborhood.interactiveCardsFor(reply)).toEqual([]);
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
