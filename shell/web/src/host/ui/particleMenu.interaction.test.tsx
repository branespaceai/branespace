import { afterEach, describe, expect, test, vi } from "vitest";
import { createParticleMenu, createParticleResizeGrip, createParticleSizeMenu, particleSizeForDrag, type ParticleSize }
  from "./particleMenu";

const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); });

function setup() {
  const owner = document.createElement("article");
  document.body.append(owner);
  let enabled = true;
  const run = vi.fn();
  const selected = vi.fn();
  owner.addEventListener("click", event => {
    if (event.target instanceof Element && event.target.closest(".particle-menu")) return;
    selected();
  });
  const menu = createParticleMenu({ owner, label: () => "Particle options: Image message",
    available: () => enabled, actions: () => [{ id: "open", label: "Open conversation", icon: "message", run }] });
  owner.append(menu.element);
  disposers.push(menu.dispose);
  const open = async () => {
    menu.trigger.focus();
    menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="menuitem"]')).not.toBeNull());
    return document.querySelector<HTMLElement>('[role="menuitem"]')!;
  };
  return { owner, menu, run, selected, open, disable() { enabled = false; menu.update(); } };
}

describe("particle overflow menu", () => {
  test("portals beyond clipping, does not select the card, and hands off focus after closing", async () => {
    const { owner, menu, run, selected, open } = setup();
    owner.style.overflow = "hidden";
    const destination = document.createElement("button"); document.body.append(destination);
    run.mockImplementation(() => destination.focus());
    menu.trigger.click();
    expect(selected).not.toHaveBeenCalled();
    const item = await open();
    expect(owner.contains(item)).toBe(false);
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(run).toHaveBeenCalledExactlyOnceWith(menu.trigger));
    expect(menu.trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(destination);
  });

  test("Escape returns focus without opening the message", async () => {
    const { menu, run, open } = setup();
    const item = await open();
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(menu.trigger.getAttribute("aria-expanded")).toBe("false"));
    expect(run).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(menu.trigger);
  });

  test.each(["filtered", "stale", "removed", "disposed"])("closes a %s card's portal and prevents stale actions", async reason => {
    const { owner, menu, run, open, disable } = setup();
    const item = await open();
    if (reason === "filtered") owner.hidden = true;
    if (reason === "stale") disable();
    if (reason === "removed") owner.remove();
    if (reason === "disposed") menu.dispose();
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(run).not.toHaveBeenCalled();
  });
});

function setupSize(defaultSize?: () => ParticleSize) {
  const root = document.createElement("div");
  root.className = "spatial-enhancement";
  const owner = document.createElement("article");
  root.append(owner);
  document.body.append(root);
  const onLayoutChanged = vi.fn();
  const size = createParticleSizeMenu({ owner, title: () => "Image message", onLayoutChanged, defaultSize });
  owner.append(size.element);
  disposers.push(size.dispose);
  const trigger = size.element.querySelector<HTMLButtonElement>(".particle-size__trigger")!;
  const items = () => [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')];
  const open = async () => {
    trigger.focus();
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(items()).toHaveLength(5));
  };
  const choose = async (label: string) => {
    await open();
    items().find(item => item.textContent === label)!
      .dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  };
  return { root, owner, size, trigger, items, onLayoutChanged, open, choose };
}

describe("particle size menu", () => {
  test("applies each size in place, spans both columns only for Wide and Large, and returns focus", async () => {
    const { owner, trigger, items, onLayoutChanged, open, choose } = setupSize();
    expect(trigger.getAttribute("aria-label")).toBe("Card size: Image message");
    const sizes = [["Compact", "compact", "false"], ["Tall", "tall", "false"], ["Wide", "wide", "true"],
      ["Large", "large", "true"], ["Regular", "regular", "false"]] as const;
    for (const [label, size, wide] of sizes) {
      await choose(label);
      expect(owner.dataset.particleSize).toBe(size);
      expect(owner.dataset.particleWide).toBe(wide);
      await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
    }
    expect(onLayoutChanged).toHaveBeenCalledTimes(sizes.length);
    await open();
    expect(items().map(item => item.getAttribute("aria-checked"))).toEqual(["false", "true", "false", "false", "false"]);
  });

  test("stays closed for a card that is not in the inline presentation", async () => {
    const { owner, trigger, onLayoutChanged } = setupSize();
    owner.hidden = true;
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(document.querySelector('[role="menu"]')).toBeNull();
    expect(onLayoutChanged).not.toHaveBeenCalled();
  });

  test.each(["filtered", "stale", "full spatial", "removed", "disposed"])("closes a %s card's sizes and refuses to resize it", async reason => {
    const { root, owner, size, items, onLayoutChanged, open } = setupSize();
    await open();
    const wide = items().find(item => item.textContent === "Wide")!;
    if (reason === "filtered") owner.hidden = true;
    if (reason === "stale") owner.setAttribute("inert", "");
    if (reason === "full spatial") root.classList.add("spatial-enhancement--full");
    if (reason === "removed") owner.remove();
    if (reason === "disposed") size.dispose();
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    wide.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(owner.dataset.particleSize).toBeUndefined();
    expect(onLayoutChanged).not.toHaveBeenCalled();
  });

  test("offers the same sizes in the ellipsis menu's Size submenu", async () => {
    const { owner, size, onLayoutChanged } = setupSize();
    const menu = createParticleMenu({ owner, label: () => "Particle options: Image message", actions: () => [], size });
    owner.append(menu.element);
    disposers.push(menu.dispose);
    menu.trigger.focus();
    menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const submenu = await vi.waitFor(() => {
      const found = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Size");
      expect(found).toBeDefined();
      return found!;
    });
    submenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    const wide = await vi.waitFor(() => {
      const found = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find(item => item.textContent === "Wide");
      expect(found).toBeDefined();
      return found!;
    });
    wide.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(owner.dataset.particleSize).toBe("wide"));
    expect(owner.dataset.particleWide).toBe("true");
    expect(onLayoutChanged).toHaveBeenCalledOnce();
  });

  test("checks the size a card shows before one is chosen, such as Compact under the density switch", async () => {
    const { owner, size, items, open } = setupSize(() => "compact");
    expect(size.current()).toBe("compact");
    await open();
    expect(items().map(item => item.getAttribute("aria-checked"))).toEqual(["true", "false", "false", "false", "false"]);
    expect(owner.dataset.particleSize).toBeUndefined();
  });

  test("offers no size, in either menu, for an app card shown fullscreen", async () => {
    const { owner, size, trigger } = setupSize();
    const menu = createParticleMenu({ owner, label: () => "Particle options: Image message", size,
      actions: () => [{ id: "open", label: "Open conversation", icon: "message", run: vi.fn() }] });
    owner.append(menu.element);
    disposers.push(menu.dispose);
    const labels = async () => {
      menu.trigger.focus();
      menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(document.querySelector('[role="menuitem"]')).not.toBeNull());
      const shown = [...document.querySelectorAll('[role="menuitem"]')].map(item => item.textContent);
      menu.close();
      await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
      return shown;
    };
    expect(await labels()).toEqual(["Open conversation", "Size"]);
    owner.classList.add("contextual-view--expanded");
    expect(size.available()).toBe(false);
    expect(await labels()).toEqual(["Open conversation"]);
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(document.querySelector('[role="menu"]')).toBeNull();
  });
});

function pointer(type: string, x: number, y: number, init: MouseEventInit = {}): MouseEvent {
  // The primary button is down from the press until the release, as in a browser.
  const buttons = type === "pointerup" || type === "pointercancel" ? 0 : 1;
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0, buttons, ...init });
  Object.defineProperty(event, "pointerId", { value: 1 });
  return event;
}

describe("particle resize grip", () => {
  test("maps a corner drag to the five sizes", () => {
    expect(particleSizeForDrag("regular", 0, 0, 300, 2)).toBe("regular");
    expect(particleSizeForDrag("regular", 120, 0, 300, 2)).toBe("wide");
    expect(particleSizeForDrag("regular", 120, 60, 300, 2)).toBe("large");
    expect(particleSizeForDrag("regular", 0, 60, 300, 2)).toBe("tall");
    expect(particleSizeForDrag("regular", 0, -60, 300, 2)).toBe("compact");
    expect(particleSizeForDrag("tall", 0, 200, 300, 2)).toBe("tall");
    expect(particleSizeForDrag("compact", 120, 0, 300, 2)).toBe("wide");
    expect(particleSizeForDrag("wide", -120, 0, 600, 2)).toBe("wide");
    expect(particleSizeForDrag("wide", -220, 0, 600, 2)).toBe("regular");
    expect(particleSizeForDrag("wide", 0, -60, 600, 2)).toBe("wide");
    expect(particleSizeForDrag("large", -220, 0, 600, 2)).toBe("tall");
    // A single column never widens or narrows.
    expect(particleSizeForDrag("regular", 300, 0, 300, 1)).toBe("regular");
    expect(particleSizeForDrag("wide", -300, 0, 300, 1)).toBe("wide");
  });

  test("steps the height once per full 56 pixels, up or down", () => {
    for (const [dy, size] of [[28, "regular"], [55, "regular"], [56, "tall"],
      [-28, "regular"], [-55, "regular"], [-56, "compact"]] as const) {
      expect(particleSizeForDrag("regular", 0, dy, 300, 2)).toBe(size);
    }
  });

  test("resizes the card live as the pointer moves, keeps it on release, and never reaches the card", () => {
    const { owner, grip, apply, reached, onLayoutChanged } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    expect(owner.dataset.particleResizing).toBe("true");
    grip.element.dispatchEvent(pointer("pointermove", 420, 120));
    // The card is Wide while the pointer is still down, and the grid lays it out at once.
    expect([owner.dataset.particleSize, owner.dataset.particleWide, grip.element.textContent])
      .toEqual(["wide", "true", "Wide"]);
    expect(onLayoutChanged).toHaveBeenCalledOnce();
    // Moving within the same size applies nothing more.
    grip.element.dispatchEvent(pointer("pointermove", 430, 125));
    grip.element.dispatchEvent(pointer("pointerup", 430, 125));
    expect(owner.dataset.particleSize).toBe("wide");
    expect(owner.dataset.particleResizing).toBeUndefined();
    expect(apply).toHaveBeenCalledExactlyOnceWith("wide");
    // A plain click on the grip changes nothing.
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointerup", 300, 120));
    grip.element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(apply).toHaveBeenCalledOnce();
    expect(reached).not.toHaveBeenCalled();
  });

  test("Escape, or moving back to the start, leaves the card exactly as it was", () => {
    const { owner, grip, apply } = setupGrip();
    // A card without a chosen size follows the density switch; a cancelled drag must not give it one.
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointermove", 300, 200));
    expect(owner.dataset.particleSize).toBe("tall");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect([owner.dataset.particleSize, owner.dataset.particleWide]).toEqual([undefined, undefined]);
    grip.element.dispatchEvent(pointer("pointerup", 300, 200));
    expect(owner.dataset.particleSize).toBeUndefined();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointermove", 420, 120));
    grip.element.dispatchEvent(pointer("pointermove", 300, 120));
    expect(owner.dataset.particleSize).toBeUndefined();
    grip.element.dispatchEvent(pointer("pointerup", 300, 120));
    expect(owner.dataset.particleSize).toBeUndefined();
    // A chosen size comes back as chosen.
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointermove", 420, 120));
    grip.element.dispatchEvent(pointer("pointerup", 420, 120));
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointermove", 300, 200));
    expect(owner.dataset.particleSize).toBe("large");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(owner.dataset.particleSize).toBe("wide");
    grip.element.dispatchEvent(pointer("pointerup", 300, 200));
    expect(apply.mock.calls.map(([size]) => size)).toEqual(["tall", undefined, "wide", undefined, "wide", "large", "wide"]);
  });

  test("ends the gesture wherever the pointer is released and swallows only the click that follows", async () => {
    const { owner, grip, apply, reached } = setupGrip();
    // Released over the card, as when the browser loses the grip's pointer capture.
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    owner.dispatchEvent(pointer("pointermove", 420, 120));
    owner.dispatchEvent(pointer("pointerup", 420, 120));
    expect(apply).toHaveBeenCalledExactlyOnceWith("wide");
    expect(owner.dataset.particleSize).toBe("wide");
    expect(owner.dataset.particleResizing).toBeUndefined();
    owner.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    // After Escape the release still ends the gesture, without opening the card.
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    owner.dispatchEvent(pointer("pointermove", 300, 200));
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    owner.dispatchEvent(pointer("pointerup", 300, 200));
    owner.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(owner.dataset.particleSize).toBe("wide");
    expect(reached).not.toHaveBeenCalled();
    await new Promise(resolve => setTimeout(resolve, 0));
    owner.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(reached).toHaveBeenCalledOnce();
  });

  test("a card disposed mid-drag keeps what it shows and is laid out no more", () => {
    const { owner, grip, apply, onLayoutChanged } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    grip.element.dispatchEvent(pointer("pointermove", 420, 120));
    grip.dispose();
    expect(apply).toHaveBeenCalledExactlyOnceWith("wide");
    expect(onLayoutChanged).toHaveBeenCalledOnce();
    expect(owner.dataset.particleResizing).toBeUndefined();
    // The window no longer follows the gesture.
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    window.dispatchEvent(pointer("pointerup", 420, 120));
    expect(apply).toHaveBeenCalledOnce();
  });

  test("a Ctrl+click, a Mac's secondary click, never starts a drag", () => {
    const { owner, grip, apply } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120, { ctrlKey: true }));
    window.dispatchEvent(pointer("pointermove", 420, 120));
    expect(owner.dataset.particleResizing).toBeUndefined();
    expect(apply).not.toHaveBeenCalled();
  });

  test("a move with the button up ends a drag whose release the page never saw", () => {
    const { owner, grip, apply, reached } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    window.dispatchEvent(pointer("pointermove", 420, 120));
    window.dispatchEvent(pointer("pointermove", 300, 200, { buttons: 0 }));
    // The release keeps what the card shows, and nothing follows the pointer any more.
    expect([owner.dataset.particleSize, owner.dataset.particleResizing]).toEqual(["wide", undefined]);
    window.dispatchEvent(pointer("pointermove", 300, 200));
    // A later release and click on the card belong to the card again.
    owner.dispatchEvent(pointer("pointerup", 300, 200));
    owner.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(apply).toHaveBeenCalledExactlyOnceWith("wide");
    expect(reached).toHaveBeenCalledTimes(2);
  });

  test("no context menu opens mid-drag, and leaving the window or a cancelled pointer restores the card", () => {
    const { owner, grip, apply } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    window.dispatchEvent(pointer("pointermove", 420, 120));
    const menu = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    owner.dispatchEvent(menu);
    expect(menu.defaultPrevented).toBe(true);
    expect(owner.dataset.particleResizing).toBe("true");
    window.dispatchEvent(new Event("blur"));
    expect([owner.dataset.particleSize, owner.dataset.particleResizing]).toEqual([undefined, undefined]);
    // After the drag a context menu opens as usual.
    const later = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    owner.dispatchEvent(later);
    expect(later.defaultPrevented).toBe(false);
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    window.dispatchEvent(pointer("pointermove", 300, 200));
    expect(owner.dataset.particleSize).toBe("tall");
    window.dispatchEvent(pointer("pointercancel", 300, 200));
    expect([owner.dataset.particleSize, owner.dataset.particleWide, owner.dataset.particleResizing])
      .toEqual([undefined, undefined, undefined]);
    expect(apply.mock.calls.map(([size]) => size)).toEqual(["wide", undefined, "tall", undefined]);
  });

  test("a release with no click after it leaves the next click alone", async () => {
    const { grip, owner, reached } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    window.dispatchEvent(pointer("pointerup", 300, 120));
    await new Promise(resolve => setTimeout(resolve, 0));
    owner.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(reached).toHaveBeenCalledOnce();
  });

  test("leaves a card that leaves the reader mid-drag alone", () => {
    const { owner, grip, apply } = setupGrip();
    grip.element.dispatchEvent(pointer("pointerdown", 300, 120));
    owner.hidden = true;
    grip.element.dispatchEvent(pointer("pointermove", 420, 120));
    // The pill names only a size the card takes.
    expect(grip.element.textContent).toBe("Regular");
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    grip.element.dispatchEvent(pointer("pointerup", 420, 120));
    expect(apply).not.toHaveBeenCalled();
    expect(owner.dataset.particleSize).toBeUndefined();
  });
});

describe("particle menu note", () => {
  test("ends the menu with a quiet note that also describes it, read as the menu opens", async () => {
    const owner = document.createElement("article");
    document.body.append(owner);
    let note: string | undefined = "Written 7 days ago · Relevance 0.96";
    const menu = createParticleMenu({ owner, label: () => "Particle options: hi", note: () => note,
      actions: () => [{ id: "open", label: "Open conversation", icon: "message", run: vi.fn() }] });
    owner.append(menu.element);
    disposers.push(menu.dispose);
    const open = async () => {
      menu.trigger.focus();
      menu.trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      return vi.waitFor(() => {
        const found = document.querySelector<HTMLElement>('[role="menu"]');
        expect(found).not.toBeNull();
        return found!;
      });
    };
    const shown = await open();
    const text = shown.querySelector<HTMLElement>(".particle-menu__note")!;
    expect(text.textContent).toBe("Written 7 days ago · Relevance 0.96");
    expect(shown.getAttribute("aria-describedby")).toBe(text.id);
    expect([...shown.querySelectorAll('[role="menuitem"]')].map(item => item.textContent)).toEqual(["Open conversation"]);
    menu.close();
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    note = undefined;
    const bare = await open();
    expect(bare.querySelector(".particle-menu__note")).toBeNull();
    expect(bare.hasAttribute("aria-describedby")).toBe(false);
  });
});

function setupGrip() {
  const root = document.createElement("div");
  root.className = "spatial-enhancement";
  const owner = document.createElement("article");
  root.append(owner);
  document.body.append(root);
  owner.getBoundingClientRect = () => new DOMRect(0, 0, 300, 120);
  const onLayoutChanged = vi.fn();
  const size = createParticleSizeMenu({ owner, title: () => "Image message", onLayoutChanged });
  disposers.push(size.dispose);
  const apply = vi.fn(size.apply);
  const reached = vi.fn();
  for (const type of ["click", "pointerdown", "pointerup"]) owner.addEventListener(type, reached);
  const grip = createParticleResizeGrip({ owner, apply, columns: () => 2, current: size.current });
  owner.append(grip.element);
  disposers.push(grip.dispose);
  return { owner, grip, apply, reached, onLayoutChanged };
}
