import { afterEach, describe, expect, test, vi } from "vitest";
import { mountThreeSpatialRenderer } from "../scene/renderer/threeRenderer";
import type { ThreeSpatialRenderer } from "../scene/renderer/contracts";
import { SpatialChrome } from "./chrome";
import { SpatialPerspective } from "./perspective";

vi.mock("../scene/renderer/threeRenderer", () => ({ mountThreeSpatialRenderer: vi.fn() }));

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
}

function renderer(): ThreeSpatialRenderer {
  return {
    backend: "webgl", syncProjection: vi.fn(), captureReaderTransition: vi.fn(),
    setMode: vi.fn(), setInteraction: vi.fn(), focus: vi.fn(() => true),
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
  const owner = new SpatialPerspective(chrome, surface, {
    satelliteExists: () => true, clearPrimaryHover: vi.fn(), preview: vi.fn(),
    selectPrimary: vi.fn(async () => {}), previewSatellite: vi.fn(),
    selectSatellite: vi.fn(async () => {}), clearHover: vi.fn(), hasSelection: () => false,
    clearSelection: vi.fn(), primaryItems: () => [], primaryCard: () => undefined,
    setCardsHidden: vi.fn(), renderInspector: vi.fn(), updateStatus: changed,
    scheduleLayout: vi.fn(), hideReaderSemanticFallback: vi.fn(),
  });
  owner.syncProjection({ ...surface, primary: [] });
  owner.mount(abort.signal);
  return { abort, owner, chrome, changed };
}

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
