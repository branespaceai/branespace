import { afterEach, describe, expect, test, vi } from "vitest";
import type { SpatialPrimaryDepthPick } from "../../geometry/primaryCardDepthField";
import type { RelationCalloutPick } from "../callouts/relationCallouts";
import type { SpatialRendererPick } from "../host/contracts";
import { HOVER_GRACE_MS, type PointerInputHost, SpatialPointerInput } from "./pointerInput";

afterEach(() => vi.useRealTimers());

function fakeHost() {
  const container = document.createElement("div");
  document.body.append(container);
  const calls: string[] = [];
  const state = {
    callout: undefined as RelationCalloutPick | undefined,
    satellite: undefined as SpatialRendererPick | undefined,
    conversation: undefined as SpatialPrimaryDepthPick | undefined,
    hovered: undefined as string | undefined,
    calloutsVisible: true,
  };
  const host: PointerInputHost = {
    container,
    signal: new AbortController().signal,
    isReader: () => false,
    pickCallout: () => state.callout,
    calloutsVisible: () => state.calloutsVisible,
    pickSatellite: () => state.satellite,
    pickConversation: () => state.conversation,
    pickSourceShell: () => false,
    rejectClick: () => false,
    hoveredSatellite: () => state.hovered,
    onSatelliteHover: (id) => {
      state.hovered = id;
      calls.push(`satellite:${id}`);
    },
    onSatelliteSelect: (pick) => calls.push(`select:${pick.satelliteId}@${pick.anchorId}`),
    onConversationHover: (id) => calls.push(`card:${id}`),
    onConversationSelect: (id) => calls.push(`selectCard:${id}`),
    onCalloutHover: (index) => calls.push(`callout:${index}`),
    onCalloutSelect: (pick) => calls.push(
      "page" in pick ? "moreCallouts" : `selectCallout:${pick.target.kind}:${pick.target.id}`,
    ),
    returnToSourceOverview: () => calls.push("overview"),
  };
  return { host, state, calls, container };
}

describe("spatial pointer input", () => {
  test("a projected application keeps its controls even when a pickable particle is behind it", () => {
    const { host, state, calls, container } = fakeHost();
    new SpatialPointerInput({ ...host, rejectClick: () => true });
    state.satellite = { satelliteId: "under-panel", anchorId: "p1" };
    const article = document.createElement("article");
    article.className = "contextual-view";
    const control = document.createElement("button");
    article.append(control);
    container.append(article);
    const ownClick = vi.fn();
    control.addEventListener("click", ownClick);
    for (const type of ["pointerdown", "pointermove", "click"]) {
      const event = new PointerEvent(type, { bubbles: true, cancelable: true, detail: 1 });
      expect(control.dispatchEvent(event)).toBe(true);
    }
    expect(ownClick).toHaveBeenCalledOnce();
    expect(calls).toEqual([]);
  });

  test("a callout plate keeps the brane's hover, takes the click, and a miss ends the hover only after a grace", () => {
    const { host, state, calls, container } = fakeHost();
    const input = new SpatialPointerInput(host);
    state.satellite = { satelliteId: "s1", anchorId: "p1" };
    expect(input.reconcile(10, 10, 1_000)).toBe(true);
    expect(calls).toEqual(["satellite:s1"]);
    expect(container.dataset.spatialPointerTarget).toBe("satellite");

    // Onto a plate: the satellite hover stays, the plate is reported once.
    state.satellite = undefined;
    state.callout = { index: 0, target: { kind: "primary", id: "p1" } };
    expect(input.reconcile(20, 10, 1_010)).toBe(true);
    expect(input.reconcile(21, 10, 1_020)).toBe(false);
    expect(calls).toEqual(["satellite:s1", "callout:0"]);
    expect(container.dataset.spatialPointerTarget).toBe("callout");
    container.dispatchEvent(new MouseEvent("click", { bubbles: true, clientX: 21, clientY: 10, detail: 1 }));
    expect(calls.at(-1)).toBe("selectCallout:primary:p1");
    state.callout = { index: 6, page: true };
    container.dispatchEvent(new MouseEvent("click", {bubbles: true, clientX: 21, clientY: 10, detail: 1}));
    expect(calls.at(-1)).toBe("moreCallouts");

    // Off the plate into empty space: the hover survives the grace, then ends.
    state.callout = undefined;
    expect(input.reconcile(21, 10, 1_020 + HOVER_GRACE_MS + 1)).toBe(false);
    expect(state.hovered).toBe("s1");
    expect(input.reconcile(30, 10, 1_030)).toBe(true);
    expect(calls.at(-1)).toBe("callout:undefined");
    expect(input.reconcile(31, 10, 1_030 + HOVER_GRACE_MS - 1)).toBe(false);
    expect(state.hovered).toBe("s1");
    expect(input.reconcile(31, 10, 1_030 + HOVER_GRACE_MS)).toBe(true);
    expect(state.hovered).toBeUndefined();
    expect(container.dataset.spatialPointerTarget).toBeUndefined();
  });

  test("another target switches the hover at once, a miss without plates ends it at once, and the grace timer needs no motion", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
    const { host, state, calls, container } = fakeHost();
    const input = new SpatialPointerInput(host);
    state.satellite = { satelliteId: "s1", anchorId: "p1" };
    input.reconcile(10, 10);
    state.satellite = undefined;
    state.conversation = { itemId: "p2" };
    expect(input.reconcile(12, 10)).toBe(true);
    expect(calls).toEqual(["satellite:s1", "satellite:undefined", "card:p2"]);

    // Without plates on screen a miss ends the hover immediately.
    state.calloutsVisible = false;
    state.conversation = undefined;
    expect(input.reconcile(14, 10)).toBe(true);
    expect(calls.at(-1)).toBe("card:undefined");
    state.calloutsVisible = true;
    state.conversation = { itemId: "p2" };
    input.reconcile(12, 10);
    expect(calls.at(-1)).toBe("card:p2");

    // The pointer rests over nothing: no further motion is needed to let go.
    state.conversation = undefined;
    container.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, clientX: 40, clientY: 10 }));
    expect(calls.at(-1)).toBe("card:p2");
    vi.advanceTimersByTime(HOVER_GRACE_MS + 5);
    expect(calls.at(-1)).toBe("card:undefined");
    input.reset();
  });
});
