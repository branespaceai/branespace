import { afterEach, describe, expect, test, vi } from "vitest";
import { createContextualViewSurface } from "../../../host/contextualViews/contextualViewSurface";
import { SpatialInstrumentBay } from "./instrumentBay";

const settle = async () => {
  await Promise.resolve();
  await Promise.resolve();
};

function mount() {
  const root = document.createElement("section");
  root.className = "spatial-enhancement";
  const layer = document.createElement("section");
  layer.className = "spatial-reader-contextual-layer";
  const dock = document.createElement("aside");
  dock.className = "contextual-view-cards";
  layer.append(dock);
  root.append(layer);
  document.body.append(root);
  const view = (title: string, record?: { recordTypeId: string; recordId: string; revision: number }) =>
    createContextualViewSurface({
      owner: dock, title, onClose: vi.fn(), onRevoke: vi.fn(), focusOnOpen: false,
      kind: record === undefined ? "tool-result" : "record", ...(record === undefined ? {} : { record }),
    });
  const abort = new AbortController();
  const onProjectedChange = vi.fn();
  const bay = new SpatialInstrumentBay(root, layer, abort.signal, { onProjectedChange });
  return { root, dock, view, bay, abort, onProjectedChange };
}

afterEach(() => { document.body.replaceChildren(); });

describe("spatial instrument bay", () => {
  test("tags views as tiles only in the full scene, projects one at a time, and folds on Escape", async () => {
    const { root, view, bay, abort, onProjectedChange } = mount();
    const chart = view("CRM query chart", { recordTypeId: "crm.query", recordId: "q-1", revision: 2 });
    const summary = view("Account summary");
    expect(chart.element.dataset.spatialInstrument).toBeUndefined();

    root.classList.add("spatial-enhancement--full");
    await settle();
    expect(chart.element.dataset.spatialInstrument).toBe("tile");
    expect(summary.element.dataset.spatialInstrument).toBe("tile");
    expect(SpatialInstrumentBay.identityOf(chart.element)).toBe("domain-record:crm.query:q-1:2");
    expect(SpatialInstrumentBay.identityOf(summary.element)).toBeUndefined();

    chart.element.querySelector("strong")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(chart.element.dataset.spatialInstrument).toBe("projected");
    expect(bay.projected).toBe(chart.element);
    expect(onProjectedChange).toHaveBeenLastCalledWith(chart.element);
    summary.element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(summary.element.dataset.spatialInstrument).toBe("projected");
    expect(chart.element.dataset.spatialInstrument).toBe("tile");

    // Clicks inside a projected view belong to the host and the app, except its title.
    const bodyClick = new MouseEvent("click", { bubbles: true, cancelable: true });
    summary.body.dispatchEvent(bodyClick);
    expect(bodyClick.defaultPrevented).toBe(false);
    expect(bay.projected).toBe(summary.element);
    summary.element.querySelector("strong")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(bay.projected).toBeUndefined();
    expect(summary.element.dataset.spatialInstrument).toBe("tile");

    bay.project(chart.element);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true }));
    expect(bay.projected).toBeUndefined();
    expect(chart.element.dataset.spatialInstrument).toBe("tile");
    expect(onProjectedChange).toHaveBeenLastCalledWith(undefined);

    // The host's own full-screen expansion keeps Escape for itself.
    bay.project(chart.element);
    chart.setExpanded(true);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true }));
    expect(bay.projected).toBe(chart.element);
    chart.setExpanded(false);

    // The host's Close collapses a tool result into a preview; that puts it
    // away. A view that was already collapsed can still be brought up.
    summary.setCompact(false);
    bay.project(summary.element);
    summary.setCompact(true);
    await settle();
    expect(bay.projected).toBeUndefined();
    expect(summary.element.dataset.spatialInstrument).toBe("tile");
    bay.project(summary.element);
    await settle();
    expect(bay.projected).toBe(summary.element);
    summary.element.hidden = true;
    await settle();
    expect(bay.projected).toBeUndefined();
    summary.element.hidden = false;
    summary.setCompact(false);
    await settle();
    // Anywhere on the header but a button folds a projected view.
    bay.project(summary.element);
    summary.element.querySelector(".contextual-view__header")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(bay.projected).toBeUndefined();
    bay.project(summary.element);
    summary.element.querySelector<HTMLElement>(".contextual-view__header button")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(bay.projected).toBe(summary.element);
    summary.setExpanded(false);
    bay.fold();
    bay.project(chart.element);

    // A view opened while the scene is up joins the bay; a closed one leaves it.
    const late = view("Late view");
    await settle();
    expect(late.element.dataset.spatialInstrument).toBe("tile");
    chart.element.remove();
    await settle();
    expect(bay.projected).toBeUndefined();

    root.classList.remove("spatial-enhancement--full");
    await settle();
    expect(summary.element.dataset.spatialInstrument).toBeUndefined();
    expect(late.element.dataset.spatialInstrument).toBeUndefined();
    abort.abort();
  });
});
