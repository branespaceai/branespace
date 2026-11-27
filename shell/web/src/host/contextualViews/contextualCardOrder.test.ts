import { afterEach, expect, test, vi } from "vitest";
import { ContextualCardOrder } from "./contextualCardOrder";
import { createContextualViewSurface } from "./contextualViewSurface";

const cleanups: (() => void)[] = [];
afterEach(() => {
  for (const dispose of cleanups.splice(0).reverse()) dispose();
  document.body.replaceChildren();
  localStorage.clear();
  vi.restoreAllMocks();
});

function fixture(conversation = "one") {
  const dock = document.createElement("aside");
  dock.className = "contextual-view-cards";
  document.body.append(dock);
  const order = new ContextualCardOrder(dock);
  cleanups.push(() => order.dispose());
  order.setConversation(conversation);
  function add(key: string) {
    const surface = createContextualViewSurface({ owner: dock, orderKey: key,
      title: key.startsWith("result:") ? "CRM query chart" : "Scene", focusOnOpen: false,
      onClose: vi.fn(), onRevoke: vi.fn() });
    cleanups.push(surface.dispose);
    const grip = surface.element.querySelector<HTMLButtonElement>(".contextual-view__move")!;
    let captured: number | undefined;
    grip.setPointerCapture = id => { captured = id; };
    grip.hasPointerCapture = id => captured === id;
    grip.releasePointerCapture = () => { captured = undefined; };
    order.refresh();
    return { ...surface, grip };
  }
  const sequence = () => [...dock.querySelectorAll<HTMLElement>(".contextual-view:not([hidden])")]
    .sort((a, b) => Number(a.style.getPropertyValue("--contextual-card-order")) -
      Number(b.style.getPropertyValue("--contextual-card-order"))).map(card => card.dataset.orderKey);
  return { dock, order, add, sequence };
}

function pointer(grip: Element, type: string, x = 10, id = 1) {
  grip.dispatchEvent(new PointerEvent(type, { pointerId: id, isPrimary: true, clientX: x, clientY: 10,
    bubbles: true, cancelable: true }));
}

function key(element: HTMLElement, value: string) {
  element.dispatchEvent(new KeyboardEvent("keydown", { key: value, bubbles: true, cancelable: true }));
}

function hitTest(hit: () => Element | null) {
  const original = Object.getOwnPropertyDescriptor(document, "elementFromPoint");
  Object.defineProperty(document, "elementFromPoint", { configurable: true, value: hit });
  cleanups.push(() => {
    if (original) Object.defineProperty(document, "elementFromPoint", original);
    else Reflect.deleteProperty(document, "elementFromPoint");
  });
}

test("dropping on a frame moves its sibling to that slot without moving either frame in the DOM", () => {
  const { add, dock, sequence } = fixture();
  const first = add("result:a"), second = add("result:b"), scene = add("file:c");
  const frame = document.createElement("iframe");
  first.body.append(frame);
  const original = frame.contentDocument!;
  const filter = original.createElement("input");
  filter.value = "Marie";
  original.body.append(filter);
  const sceneFrame = document.createElement("iframe");
  scene.body.append(sceneFrame);
  const sceneDocument = sceneFrame.contentDocument;
  scene.element.dataset.particleWide = "true";
  expect(scene.grip.nextElementSibling).toBe(scene.element.querySelector(".particle-size"));
  hitTest(() => frame);
  pointer(scene.grip, "pointerdown");
  pointer(scene.grip, "pointermove", 80);
  expect(first.element.hasAttribute("data-move-target")).toBe(true);
  expect(scene.grip.hasPointerCapture(1)).toBe(true);
  pointer(scene.grip, "pointerup", 80);
  scene.grip.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  expect(sequence()).toEqual(["file:c", "result:a", "result:b"]);
  expect(dock.querySelectorAll("[data-move-source], [data-move-target]")).toHaveLength(0);
  expect(dock.hasAttribute("data-moving-card")).toBe(false);
  expect([...dock.querySelectorAll("article")]).toEqual([first.element, second.element, scene.element]);
  expect(frame.contentDocument).toBe(original);
  expect(filter.value).toBe("Marie");
  expect(sceneFrame.contentDocument).toBe(sceneDocument);
  expect(scene.element.dataset.particleWide).toBe("true");
});

test("keyboard and two-grip moves use the current visible slots, even for cards with the same title", () => {
  const { add, dock, sequence } = fixture();
  const a = add("result:a"), b = add("result:b"), c = add("file:c");
  const writes = vi.spyOn(Storage.prototype, "setItem");
  key(a.grip, "ArrowLeft");
  c.grip.click();
  key(c.grip, "Escape");
  expect(c.grip.getAttribute("aria-pressed")).toBe("false");
  expect(writes).not.toHaveBeenCalled();
  key(b.grip, "ArrowUp");
  expect(sequence()).toEqual(["result:b", "result:a", "file:c"]);
  expect(dock.querySelector("[aria-live]")?.textContent).toBe("Card moved to position 1 of 3.");
  expect(document.activeElement).toBe(b.grip);
  a.element.hidden = true;
  c.grip.click();
  b.grip.click();
  expect(sequence()).toEqual(["file:c", "result:b"]);
  a.element.hidden = false;
  expect(sequence()).toEqual(["file:c", "result:a", "result:b"]);
  expect(writes).toHaveBeenCalledTimes(2);
});

test("saved order survives remount and partial discovery; a second conversation starts in its own order", () => {
  const original = fixture();
  original.add("result:a");
  const b = original.add("result:b");
  key(b.grip, "ArrowLeft");
  const restored = fixture();
  restored.add("file:new");
  restored.add("result:a");
  restored.add("result:b");
  expect(restored.sequence()).toEqual(["result:b", "result:a", "file:new"]);
  restored.order.setConversation("two");
  expect(restored.sequence()).toEqual(["file:new", "result:a", "result:b"]);
  expect(original.sequence()).toEqual(["result:b", "result:a"]);
});

test("canceled, foreign and interrupted drops never commit an order or block later frame input", () => {
  const { add, dock, order, sequence } = fixture();
  const a = add("result:a"), b = add("file:b");
  const foreign = fixture("two").add("result:a");
  const writes = vi.spyOn(Storage.prototype, "setItem");
  let target = b.element;
  hitTest(() => target);
  for (const cancel of ["pointercancel", "lostpointercapture", "Escape", "outside", "hidden", "removed"] as const) {
    pointer(a.grip, "pointerdown");
    pointer(a.grip, "pointermove", 30, 2);
    expect(a.element.hasAttribute("data-move-source")).toBe(false);
    pointer(a.grip, "pointermove", 30);
    if (cancel === "Escape") key(a.grip, cancel);
    else if (cancel === "outside") {
      target = foreign.element;
      pointer(a.grip, "pointerup", 30);
    } else if (cancel === "hidden") {
      a.element.hidden = true; order.refresh(); a.element.hidden = false;
    } else if (cancel === "removed") {
      a.element.remove(); order.refresh(); dock.insertBefore(a.element, b.element);
    } else pointer(a.grip, cancel);
    target = b.element;
    expect(dock.hasAttribute("data-moving-card")).toBe(false);
    expect(a.grip.hasPointerCapture(1)).toBe(false);
    expect(sequence()).toEqual(["result:a", "file:b"]);
  }
  expect(writes).not.toHaveBeenCalled();
});

test("card content, size controls, fullscreen and the spatial scene do not start moves", () => {
  const { add, dock } = fixture();
  const a = add("result:a");
  pointer(a.grip, "pointerdown");
  expect(dock.hasAttribute("data-moving-card")).toBe(false);
  add("file:b");
  for (const element of [a.body, a.element.querySelector(".particle-size__trigger")!]) {
    pointer(element, "pointerdown");
    expect(dock.hasAttribute("data-moving-card")).toBe(false);
  }
  for (const [element, name] of [[a.element, "contextual-view--expanded"], [dock, "spatial-enhancement--full"]] as const) {
    element.classList.add(name);
    pointer(a.grip, "pointerdown"); a.grip.click();
    expect(a.grip.getAttribute("aria-pressed")).toBe("false");
    expect(dock.hasAttribute("data-moving-card")).toBe(false);
    element.classList.remove(name);
  }
});

test("a damaged or unavailable browser preference leaves the cards movable", () => {
  localStorage.setItem("branespace.contextual-card-order.v1:one", "{");
  const { add, order, sequence } = fixture();
  add("result:a");
  const b = add("file:b");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage full"); });
  key(b.grip, "ArrowLeft");
  order.refresh();
  expect(sequence()).toEqual(["file:b", "result:a"]);
});
