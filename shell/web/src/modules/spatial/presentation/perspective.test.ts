import { afterEach, describe, expect, test, vi } from "vitest";
import { mountThreeSpatialRenderer } from "../scene/renderer/host/threeRenderer";
import type { ThreeSpatialRenderer } from "../scene/renderer/host/contracts";
import { SpatialChrome } from "./chrome";
import { SpatialPerspective } from "./perspective";
import type { SourceContinuation } from "../instruments/sourceNavigator";

vi.mock("../scene/renderer/host/threeRenderer", () => ({ mountThreeSpatialRenderer: vi.fn() }));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
}

function renderer(): ThreeSpatialRenderer {
  return {
    backend: "webgl", syncProjection: vi.fn(), captureReaderTransition: vi.fn(),
    setMode: vi.fn(), setInteraction: vi.fn(), setInstrument: vi.fn(), frameTable: vi.fn(), focus: vi.fn(() => true),
    clearFocus: vi.fn(() => false), pick: vi.fn(() => undefined),
    refreshAnchors: vi.fn(), resize: vi.fn(), setTransform: vi.fn(), dispose: vi.fn(),
  };
}

function fixture(sourceContinuation?: SourceContinuation) {
  const abort = new AbortController();
  const container = document.createElement("section");
  document.body.append(container);
  const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
  chrome.mount();
  const surface = { readerRoot: document.createElement("main"), composerRoot: document.createElement("form") };
  const changed = vi.fn();
  const callbacks = {
    sourceContinuation,
    satelliteExists: () => true, clearPrimaryHover: vi.fn(), preview: vi.fn(),
    selectPrimary: vi.fn(async () => {}), previewSatellite: vi.fn(),
    selectSatellite: vi.fn(async () => {}), clearHover: vi.fn(), hasSelection: () => false,
    clearSelection: vi.fn(), primaryItems: () => [], primaryCard: () => undefined,
    setCardsHidden: vi.fn(), renderInspector: vi.fn(), updateStatus: changed,
    scheduleLayout: vi.fn(), hideReaderSemanticFallback: vi.fn(),
  };
  const owner = new SpatialPerspective(chrome, surface, callbacks);
  owner.syncProjection({ ...surface, primary: [] });
  owner.mount(abort.signal);
  return { abort, owner, chrome, changed, callbacks };
}

describe("perspective instrument", () => {
  afterEach(() => { vi.clearAllMocks(); document.body.replaceChildren(); });

  test("forwards the view in hand to the renderer, including one mounted later", async () => {
    const fake = renderer();
    const pending = deferred<ThreeSpatialRenderer | undefined>();
    vi.mocked(mountThreeSpatialRenderer).mockReturnValueOnce(pending.promise);
    const { owner } = fixture();
    const element = document.createElement("article");
    owner.setInstrument({ satelliteId: "domain-record:crm.query:q-1:2", element });
    pending.resolve(fake);
    await vi.waitFor(() => expect(fake.setInstrument).toHaveBeenCalled());
    expect(fake.setInstrument).toHaveBeenLastCalledWith({ satelliteId: "domain-record:crm.query:q-1:2", element });
    owner.setInstrument(undefined);
    expect(fake.setInstrument).toHaveBeenLastCalledWith(undefined);
    owner.dispose();
  });
});

describe("perspective targeting keys", () => {
  afterEach(() => { vi.clearAllMocks(); document.body.replaceChildren(); });

  test("Escape dismisses the pinned item before a hover and lets its owner restore the parent once", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { owner, callbacks, abort } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    owner.toggleMode();
    callbacks.hasSelection = () => true;
    owner.syncInteraction({ selectedSatelliteId: "pin", hoveredSatelliteId: "another" });
    const dialog = document.createElement("dialog");
    const close = document.createElement("button");
    dialog.append(close);
    document.body.append(dialog);
    dialog.addEventListener("keydown", () => dialog.replaceChildren());
    close.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(callbacks.clearSelection).not.toHaveBeenCalled();
    dialog.setAttribute("open", "");
    document.addEventListener("keydown", () => dialog.remove(), { once: true });
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(callbacks.clearSelection).not.toHaveBeenCalled();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true }));
    expect(callbacks.clearSelection).toHaveBeenCalledOnce();
    expect(fake.clearFocus).not.toHaveBeenCalled();
    expect(owner.fullSpatial).toBe(true);
    abort.abort();
    owner.dispose();
  });

  test("arrows walk the related particles in order, Enter opens the target and Escape lets it go", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { owner, callbacks } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    const satellites = [
      { id: "s1", type: "Account details", title: "OpenAI", summary: "" },
      { id: "s2", type: "Contact details", title: "Dario Amodei", summary: "" },
    ];
    owner.syncProjection({ readerRoot: document.createElement("main"), composerRoot: document.createElement("form"), primary: [], satellites });
    const key = (key: string, init: KeyboardEventInit = {}) =>
      window.dispatchEvent(new KeyboardEvent("keydown", { key, cancelable: true, ...init }));

    // In the reader the keys mean nothing to the scene.
    key("ArrowRight");
    expect(callbacks.previewSatellite).not.toHaveBeenCalled();

    owner.toggleMode();
    key("ArrowRight");
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith("s1");
    owner.syncInteraction({ hoveredSatelliteId: "s1" });
    key("ArrowRight");
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith("s2");
    owner.syncInteraction({ hoveredSatelliteId: "s2" });
    key("ArrowLeft");
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith("s1");
    owner.syncInteraction({ hoveredSatelliteId: "s1" });
    // A modifier chord and a typing field are left alone.
    key("ArrowRight", { metaKey: true });
    expect(callbacks.previewSatellite).toHaveBeenCalledTimes(3);
    key("Enter");
    expect(callbacks.selectSatellite).toHaveBeenCalledWith("s1");
    key("t");
    expect(fake.frameTable).toHaveBeenCalledOnce();
    key("Escape");
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith(undefined);
    owner.dispose();
  });
});

describe("perspective scene entry", () => {
  afterEach(() => { vi.clearAllMocks(); document.body.replaceChildren(); });

  test("entering the full scene clears the reader's hover before the renderer switches mode", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { owner, callbacks } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    owner.toggleMode();
    expect(callbacks.clearHover).toHaveBeenCalledOnce();
    const setMode = vi.mocked(fake.setMode).mock;
    const entry = setMode.calls.findIndex(([mode]) => mode === "sphere");
    expect(entry).toBeGreaterThanOrEqual(0);
    expect(vi.mocked(callbacks.clearHover).mock.invocationCallOrder[0]!)
      .toBeLessThan(setMode.invocationCallOrder[entry]!);
    owner.dispose();
  });
});

describe("source inspection", () => {
  afterEach(() => { vi.clearAllMocks(); document.body.replaceChildren(); });

  function sourceProjection(count: number) {
    const satellites = Array.from({ length: count }, (_, index) => ({
      id: `s${index + 1}`, type: "Record", title: `Document ${index + 1}`, summary: "",
      sourceId: "documents", sourceTitle: "Documents", sourceKind: "module" as const,
    }));
    return {
      readerRoot: document.createElement("main"), composerRoot: document.createElement("form"),
      primary: [{ id: "a", role: "assistant" as const, title: "Message", summary: "",
        element: document.createElement("p"), cardElement: document.createElement("button") }],
      satellites, relations: satellites.map((item, index) => ({
        anchorId: "a", satelliteId: item.id, rank: index + 1, similarity: .9,
      })),
    };
  }

  test("gives each message its own text and speaker, keeps a full conversation title, and hides single-page controls", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { chrome, owner, callbacks, abort } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    const title = "Preparing a Checkerboard Cube in Shumbark Studio and reviewing how the individual materials look";
    const original = sourceProjection(0);
    const primary = [{ role: "user" as const, title: "You", summary: "Can you make a **Checkerboard Cube**?" },
      { role: "assistant" as const, title: "Assistant", summary:
        "I prepared an interactive Checkerboard Cube in Shumbark. Rotate the cube to inspect the light and dark squares." },
      { role: "user" as const, title: "You", summary: "Can you soften the reflections?" },
      { role: "assistant" as const, title: "Assistant", summary: "I softened the reflections." },
    ].map((text, index) => ({ ...original.primary[0]!, ...text, id: `m${index}`, sourceId: "scene", sourceTitle: title }));
    owner.syncProjection({ ...original, primary });
    owner.toggleMode();
    vi.mocked(mountThreeSpatialRenderer).mock.calls[0]![1]!.onSourceFocus?.("scene");
    const nav = chrome.root.querySelector<HTMLElement>('nav[aria-label="Source items"]')!;
    expect(nav.parentElement).toBe(chrome.readout.parentElement);
    expect(nav.querySelector("strong")!.textContent).toBe(title);
    expect(nav.querySelector('[role="status"]')!.textContent).toBe("4 messages");
    for (const label of ["Next page", "Previous page"]) {
      expect(nav.querySelector<HTMLButtonElement>(`[aria-label="${label}"]`)!.hidden).toBe(true);
    }
    expect(owner.sourceItemButton("m0")!.getAttribute("aria-label")).toBe("Can you make a Checkerboard Cube?");
    const answer = owner.sourceItemButton("m1")!;
    expect(answer.querySelector(".spatial-source-navigation__speaker")!.textContent).toBe("Assistant");
    expect(answer.getAttribute("aria-label")).toBe("I prepared an interactive Checkerboard Cube in Shumbark.");
    expect(answer.querySelector(".spatial-source-navigation__excerpt")!.textContent).toMatch(/Rotate the cube/);
    answer.click();
    expect(callbacks.selectPrimary).toHaveBeenCalledWith("m1");
    const list = nav.querySelector("ol")!;
    vi.spyOn(list, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 20, 240, 90));
    vi.spyOn(answer, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 70, 240, 140));
    owner.focusSourceMemberControl();
    expect(list.scrollTop).toBe(50); // Keep the beginning of a row taller than the available space readable.
    expect(document.activeElement).toBe(answer);
    owner.syncProjection({ ...original, primary });
    expect(owner.sourceItemButton("m1")).toBe(answer);
    abort.abort();
    owner.dispose();
  });

  test("loads one existing continuation only when asked and shows its newly reachable page", async () => {
    const fake = renderer(), pending = deferred<boolean>();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    let hasCursor = true;
    const load = vi.fn(() => pending.promise);
    const { chrome, owner, abort } = fixture(kind => kind === "module" && hasCursor ? load : undefined);
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    owner.syncProjection(sourceProjection(24));
    owner.toggleMode();
    vi.mocked(mountThreeSpatialRenderer).mock.calls[0]![1]!.onSourceFocus?.("documents");
    const nav = chrome.root.querySelector<HTMLElement>('nav[aria-label="Source items"]')!;
    const byText = (text: string) => [...nav.querySelectorAll("button")].find(
      button => (button.getAttribute("aria-label") ?? button.textContent) === text)!;
    const more = byText("Load more related items");
    expect(more.hidden).toBe(true);
    byText("Next page").click();
    byText("Next page").click();
    expect(more.hidden).toBe(false);
    expect(nav.querySelector('[role="status"]')!.textContent).toBe("17–24 of 24 loaded");
    expect(load).not.toHaveBeenCalled();
    more.click();
    more.click();
    expect(load).toHaveBeenCalledOnce();
    expect(more.disabled).toBe(true);
    hasCursor = false;
    owner.syncProjection(sourceProjection(31));
    pending.resolve(true);
    await vi.waitFor(() => expect(owner.sourceItemButton("s29")).toBeDefined());
    expect(more.hidden).toBe(true);
    expect(nav.querySelector('[role="status"]')!.textContent).toBe("25–31 of 31");
    abort.abort();
    owner.dispose();
  });

  test("keeps item 29 on the same page through reordered results, an arrival, and transient refresh", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { owner, chrome, callbacks, abort } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    const original = sourceProjection(31);
    owner.syncProjection(original);
    owner.toggleMode();
    vi.mocked(mountThreeSpatialRenderer).mock.calls[0]![1]!.onSourceFocus?.("documents");
    const nav = chrome.root.querySelector<HTMLElement>('nav[aria-label="Source items"]')!;
    const next = nav.querySelector<HTMLButtonElement>('button[aria-label="Next page"]')!;
    const range = nav.querySelector('[role="status"]')!;
    expect(nav.hidden).toBe(false);
    expect(nav.querySelectorAll("li")).toHaveLength(8);
    next.focus();
    next.click(); next.click(); next.click();
    expect(range.textContent).toBe("25–31 of 31");
    expect(document.activeElement).toBe(owner.sourceItemButton("s25"));
    const target = owner.sourceItemButton("s29")!;
    target.click();
    expect(callbacks.selectSatellite).toHaveBeenCalledWith("s29");
    owner.syncInteraction({ selectedSatelliteId: "s29" });
    const updated = sourceProjection(32);
    const reordered = { ...original, satellites: [...updated.satellites].reverse(),
      relations: updated.relations.map((edge, index) => ({ ...edge, rank: 32 - index })) };
    owner.syncProjection(reordered);
    expect(range.textContent).toBe("25–32 of 32");
    expect(owner.sourceItemButton("s29")).toBe(target);
    expect([...nav.querySelectorAll("li button")].map(button => button.textContent)).toEqual(
      Array.from({ length: 8 }, (_, i) => `Document ${i + 25}`),
    );
    owner.syncProjection({ ...original, satellites: [], refreshingSourceKinds: ["module"] });
    expect(nav.hidden).toBe(false);
    expect(nav.querySelectorAll("li")).toHaveLength(0);
    expect(owner.sourceItemButton("s29")).toBeUndefined();
    owner.syncProjection(reordered);
    expect(owner.focusSourceMemberControl()).toBe(true);
    expect(document.activeElement).toBe(owner.sourceItemButton("s29"));
    owner.toggleMode();
    expect(nav.hidden).toBe(true);
    expect(vi.mocked(fake.syncProjection).mock.lastCall![0].sourcePage).toBeUndefined();
    abort.abort();
    owner.dispose();
  });

  test("arrows reach an item beyond the overview GPU budget using only this source's members", async () => {
    const fake = renderer();
    vi.mocked(mountThreeSpatialRenderer).mockResolvedValueOnce(fake);
    const { owner, callbacks, abort } = fixture();
    await vi.waitFor(() => expect(fake.syncProjection).toHaveBeenCalled());
    const projection = sourceProjection(70);
    // Metadata enumeration can differ from the provider's ranked render order.
    owner.syncProjection({ ...projection, satellites: [...projection.satellites].reverse() });
    owner.toggleMode();
    const events = vi.mocked(mountThreeSpatialRenderer).mock.calls[0]![1]!;
    events.onSemanticProjectionStatus?.({ renderedSatelliteIds: projection.satellites.slice(0, 64).map(item => item.id), omittedSatelliteIds: [] });
    const press = (key: string) => window.dispatchEvent(new KeyboardEvent("keydown", { key, cancelable: true }));
    press("ArrowLeft");
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith("s64");
    events.onSourceFocus?.("documents");
    const first = owner.sourceItemButton("s1")!;
    first.focus();
    for (const key of ["ArrowRight", "PageDown"]) {
      expect(first.dispatchEvent(new KeyboardEvent("keydown", { key, shiftKey: true, bubbles: true, cancelable: true }))).toBe(true);
      expect(document.activeElement).toBe(first);
      expect(owner.sourceItemButton("s1")).toBe(first);
    }
    const source = document.createElement("button");
    document.body.append(source);
    source.focus();
    source.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(owner.sourceItemButton("s1"));
    owner.sourceItemButton("s1")!.click();
    expect(callbacks.selectSatellite).toHaveBeenCalledWith("s1");
    for (let i = 0; i < 7; i++) press("PageDown");
    const lastOnPage = owner.sourceItemButton("s64")!;
    lastOnPage.focus();
    lastOnPage.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    expect(callbacks.previewSatellite).toHaveBeenLastCalledWith("s65");
    expect(document.activeElement).toBe(owner.sourceItemButton("s65"));
    expect(vi.mocked(fake.syncProjection).mock.lastCall![0].sourcePage).toMatchObject({
      sourceId: "documents", pageIndex: 8, total: 70, memberKeys: projection.satellites.slice(64).map(item => `satellite:${item.id}`),
    });
    press("Enter");
    expect(callbacks.selectSatellite).toHaveBeenCalledWith("s65");
    abort.abort();
    owner.dispose();
  });
});

describe("perspective renderer lifetime", () => {
  afterEach(() => { vi.clearAllMocks(); document.body.replaceChildren(); });

  test("a renderer resolving after disposal is released without publication", async () => {
    const pending = deferred<ThreeSpatialRenderer | undefined>();
    vi.mocked(mountThreeSpatialRenderer).mockReturnValueOnce(pending.promise);
    const { owner, abort, changed } = fixture();
    owner.dispose();
    abort.abort();
    const late = renderer();
    pending.resolve(late);
    await pending.promise;
    expect(late.dispose).toHaveBeenCalledOnce();
    expect(late.syncProjection).not.toHaveBeenCalled();
    expect(changed).not.toHaveBeenCalled();
    expect(owner.accelerated).toBe(false);
  });

  test("context loss during initialization fences a later accelerated renderer", async () => {
    const pending = deferred<ThreeSpatialRenderer | undefined>();
    vi.mocked(mountThreeSpatialRenderer).mockReturnValueOnce(pending.promise);
    const { owner, abort, chrome } = fixture();
    const callbacks = vi.mocked(mountThreeSpatialRenderer).mock.calls[0]![1]!;
    callbacks.onAccelerationLost?.();
    const late = renderer();
    pending.resolve(late);
    await pending.promise;
    expect(late.dispose).toHaveBeenCalledOnce();
    expect(late.syncProjection).not.toHaveBeenCalled();
    expect(owner.state).toBe("reader-only");
    expect(chrome.mode.disabled).toBe(true);
    expect(owner.fullSpatial).toBe(false);
    owner.dispose();
    abort.abort();
  });
});
