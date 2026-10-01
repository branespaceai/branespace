import { afterEach, describe, expect, test, vi } from "vitest";
import { mountThreeSpatialRenderer } from "../scene/renderer/host/threeRenderer";
import type { ThreeSpatialRenderer } from "../scene/renderer/host/contracts";
import { SpatialChrome } from "./chrome";
import { SpatialPerspective } from "./perspective";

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

function fixture() {
  const abort = new AbortController();
  const container = document.createElement("section");
  document.body.append(container);
  const chrome = new SpatialChrome(container, abort.signal, vi.fn(), vi.fn());
  chrome.mount();
  const surface = { readerRoot: document.createElement("main"), composerRoot: document.createElement("form") };
  const changed = vi.fn();
  const callbacks = {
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
