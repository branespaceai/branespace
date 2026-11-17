import { afterEach, describe, expect, test, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createContextualViewSurface } from "./contextualViewSurface";

const TITLE = "Opportunity planner";

function setup() {
  const owner = document.createElement("div");
  document.body.append(owner);
  const onClose = vi.fn();
  const onRevoke = vi.fn();
  const options = { owner, title: TITLE, onClose, onRevoke };
  const surface = createContextualViewSurface(options);
  return { owner, surface, onClose, onRevoke };
}

function button(element: HTMLElement, label: string): HTMLButtonElement {
  const match = [...element.querySelectorAll("button")].find((candidate) =>
    candidate.getAttribute("aria-label") === label || candidate.textContent === label);
  if (!match) throw new Error(`Missing button: ${label}`);
  return match;
}

function mountDraft(body: HTMLElement) {
  const frame = document.createElement("iframe");
  frame.title = "Plugin view";
  body.append(frame);
  // A same-origin test frame exposes draft state so a remount cannot pass unnoticed.
  // Production opaque frames remain inaccessible to the host.
  const frameDocument = frame.contentDocument!;
  const draft = frameDocument.createElement("input");
  draft.value = "Unsaved draft";
  frameDocument.body.append(draft);
  return { frame, frameDocument, draft };
}

afterEach(() => { document.body.replaceChildren(); vi.restoreAllMocks(); });

describe("contextual particle surface", () => {
  test("sizes the card in place without losing frame state or changing fullscreen behavior", async () => {
    const style = document.createElement("style");
    // jsdom does not apply cascade layers; flatten this one layer for visibility checks.
    const particleCss = readFileSync(resolve(process.cwd(), "src/host/ui/particle-menu.css"), "utf8");
    style.textContent = particleCss.replace("@layer br.layout {", "").replace(/}\s*$/, "") +
      readFileSync(resolve(process.cwd(), "src/host/contextualViews/contextual-views.css"), "utf8");
    const owner = document.createElement("div"); owner.className = "spatial-enhancement";
    document.body.append(style, owner);
    const onLayoutChanged = vi.fn(), onClose = vi.fn();
    const surface = createContextualViewSurface({ owner, title: TITLE, onClose, onRevoke: vi.fn(), onLayoutChanged });
    const { frame, frameDocument, draft } = mountDraft(surface.body);
    const size = button(surface.element, `Card size: ${TITLE}`);
    const control = size.closest<HTMLElement>(".particle-size")!;
    const menu = surface.element.querySelector(".particle-menu")!;
    expect(control.nextElementSibling).toBe(menu);
    const regularColumn = getComputedStyle(surface.element).gridColumn;
    const choose = async (label: string) => {
      size.focus();
      size.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      const item = await vi.waitFor(() => {
        const match = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
          .find(candidate => candidate.textContent === label);
        expect(match).toBeDefined();
        return match!;
      });
      item.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
    };
    await choose("Wide");
    expect(surface.element.dataset.particleSize).toBe("wide");
    expect(getComputedStyle(surface.element).gridColumn).toBe("1 / -1");
    expect(surface.displayMode()).toBe("inline");
    expect(onLayoutChanged).toHaveBeenCalledOnce();
    await vi.waitFor(() => expect(document.activeElement).toBe(size));

    surface.setExpanded(true);
    expect(getComputedStyle(control).display).toBe("none");
    surface.setExpanded(false);
    expect(getComputedStyle(control).display).toBe("inline-flex");
    expect(surface.element.dataset.particleSize).toBe("wide");
    expect(getComputedStyle(surface.element).gridColumn).toBe("1 / -1");
    owner.classList.add("spatial-enhancement--full");
    expect(getComputedStyle(control).display).toBe("none");
    expect(getComputedStyle(surface.element).gridColumn).toBe(regularColumn);
    owner.classList.remove("spatial-enhancement--full");
    // Tall keeps one column; jsdom cannot resolve the taller min() height, so the size is the evidence.
    await choose("Tall");
    expect(surface.element.dataset.particleSize).toBe("tall");
    expect(getComputedStyle(surface.element).gridColumn).toBe(regularColumn);
    await choose("Regular");
    expect(surface.element.dataset.particleSize).toBe("regular");
    expect(getComputedStyle(surface.element).gridColumn).toBe(regularColumn);
    expect(frame.parentElement).toBe(surface.body);
    expect(frame.contentDocument).toBe(frameDocument);
    expect(draft.value).toBe("Unsaved draft");
    // Like the ellipsis menu, the size control relies on Kobalte's document delegation, so a
    // pointer click passes the surface's guard; the surface itself must not act on it.
    size.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(onClose).not.toHaveBeenCalled();
    expect(surface.displayMode()).toBe("inline");
    expect(surface.element.dataset.particleSize).toBe("regular");
    surface.dispose();
  });

  test("uses the compact reader menu to expand without remounting the frame", async () => {
    const owner = document.createElement("div"); owner.className = "spatial-enhancement";
    document.body.append(owner);
    const surface = createContextualViewSurface({ owner, title: TITLE, onClose: vi.fn(), onRevoke: vi.fn() });
    const { frame, frameDocument, draft } = mountDraft(surface.body);
    const trigger = surface.element.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
    expect(document.activeElement).toBe(trigger);
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const labels = () => [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].map(item => item.textContent);
    expect(labels()).toContain("Size");
    const expand = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent === "Expand")!;
    expect(expand).toBeDefined();
    expand.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(surface.displayMode()).toBe("expanded"));
    expect(frame.contentDocument).toBe(frameDocument);
    expect(draft.value).toBe("Unsaved draft");
    expect(document.activeElement).toBe(trigger);
    // Fullscreen has no inline size, so the menu offers none.
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(labels()).toContain("Collapse"));
    expect(labels()).not.toContain("Size");
    surface.dispose();
    expect(document.querySelector('[role="menu"]')).toBeNull();
  });

  test("shows the reader's compact density as the size of a card without a chosen one", async () => {
    const owner = document.createElement("div");
    owner.className = "spatial-enhancement";
    Object.assign(owner.dataset, { readerLayout: "grid", readerDensity: "compact" });
    document.body.append(owner);
    const surface = createContextualViewSurface({ owner, title: TITLE, onClose: vi.fn(), onRevoke: vi.fn() });
    const size = button(surface.element, `Card size: ${TITLE}`);
    size.focus();
    size.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const checked = await vi.waitFor(() => {
      const items = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')];
      expect(items).toHaveLength(5);
      return items.filter(item => item.getAttribute("aria-checked") === "true").map(item => item.textContent);
    });
    expect(checked).toEqual(["Compact"]);
    expect(surface.element.dataset.particleSize).toBeUndefined();
    // The stylesheet applies the density only to app cards without a chosen size.
    expect(readFileSync(resolve(process.cwd(), "src/host/contextualViews/contextual-views.css"), "utf8")).toContain(
      '[data-reader-density="compact"]:not(.spatial-enhancement--full) .contextual-view:not(.contextual-view--compact)' +
      ":not(.contextual-view--expanded):not([data-particle-size])");
    surface.dispose();
  });

  test("raises the isolated workspace above navigation only while a card is expanded", () => {
    const css = readFileSync(resolve(process.cwd(), "src/styles/chrome/product-shell.css"), "utf8");
    // jsdom does not apply cascade layers; Chromium checks the full Shell.
    const rules = [".product-stage", ".product-toolbar", ".product-shell > .shell-recovery-region"].map(selector => {
      const start = css.indexOf(`${selector} {`);
      expect(start).toBeGreaterThanOrEqual(0);
      return css.slice(start, css.indexOf("}", start) + 1);
    });
    const style = document.createElement("style");
    style.textContent = rules.join("\n") + readFileSync(resolve(process.cwd(), "src/host/contextualViews/contextual-views.css"), "utf8");
    const shell = document.createElement("div"); shell.className = "product-shell";
    const toolbar = document.createElement("header"); toolbar.className = "product-toolbar";
    const recovery = document.createElement("div"); recovery.className = "shell-recovery-region";
    const stage = document.createElement("div"); stage.className = "product-stage";
    shell.append(recovery, toolbar, stage); document.body.append(style, shell);
    const surface = createContextualViewSurface({ owner: stage, title: TITLE, onClose: vi.fn(), onRevoke: vi.fn() });
    const initialStack = getComputedStyle(stage).zIndex;
    button(surface.element, `Expand ${TITLE}`).click();
    expect(getComputedStyle(stage).isolation).toBe("isolate");
    expect(Number(getComputedStyle(stage).zIndex)).toBeGreaterThan(Number(getComputedStyle(toolbar).zIndex));
    expect(Number(getComputedStyle(stage).zIndex)).toBeLessThan(Number(getComputedStyle(recovery).zIndex));
    button(surface.element, `Collapse ${TITLE}`).click();
    expect(getComputedStyle(stage).zIndex).toBe(initialStack);
  });

  test("fits the iframe to the card instead of inheriting the workspace minimum height", () => {
    const style = document.createElement("style");
    // jsdom does not apply @layer rules. Lift the real workspace iframe rule
    // out of its layer; Chromium verification exercises the complete cascade.
    const workspace = readFileSync(resolve(process.cwd(), "src/styles/workspace/workspace.css"), "utf8");
    const workspaceFrameRule = workspace.match(/\.sandbox-plugin-view-frame\s*\{[^}]+\}/)?.[0];
    expect(workspaceFrameRule).toBeDefined();
    style.textContent = workspaceFrameRule +
      readFileSync(resolve(process.cwd(), "src/host/contextualViews/contextual-views.css"), "utf8");
    document.body.append(style);
    const { surface } = setup();
    const { frame } = mountDraft(surface.body);
    frame.className = "sandbox-plugin-view-frame";
    const workspaceFrame = document.createElement("iframe");
    workspaceFrame.className = "sandbox-plugin-view-frame";
    document.body.append(workspaceFrame);
    for (const expanded of [false, true, false]) {
      surface.element.classList.toggle("contextual-view--expanded", expanded);
      expect(getComputedStyle(frame).minHeight).toBe("0px");
      expect(getComputedStyle(frame).height).toBe("100%");
      expect(getComputedStyle(workspaceFrame).minHeight).toBe("680px");
    }
  });

  test("exposes a labelled article and a unique body controlled by its expansion button", () => {
    const first = setup().surface;
    const second = setup().surface;
    expect(first.element.tagName).toBe("ARTICLE");
    expect(first.element.getAttribute("aria-label")).toContain(TITLE);
    expect(first.body.id).not.toBe("");
    expect(second.body.id).not.toBe(first.body.id);
    const expand = button(first.element, `Expand ${TITLE}`);
    expect(expand.getAttribute("aria-controls")).toBe(first.body.id);
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(first.displayMode()).toBe("inline");
  });

  test("expands and collapses without reparenting or recreating the mounted plugin draft", () => {
    const { owner, surface, onClose } = setup();
    const { frame, frameDocument, draft } = mountDraft(surface.body);
    const expand = button(surface.element, `Expand ${TITLE}`);
    const bodyParent = surface.body.parentElement;
    expand.focus();
    expand.click();
    expect(surface.displayMode()).toBe("expanded");
    expect(expand.getAttribute("aria-expanded")).toBe("true");
    expect(button(surface.element, `Collapse ${TITLE}`)).toBe(expand);
    expect(surface.element.parentElement).toBe(owner);
    expect(surface.body.parentElement).toBe(bodyParent);
    expect(frame.parentElement).toBe(surface.body);
    expect(frame.contentDocument).toBe(frameDocument);
    expect(frameDocument.querySelector("input")).toBe(draft);
    expect(draft.value).toBe("Unsaved draft");
    expand.click();
    expect(surface.displayMode()).toBe("inline");
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(button(surface.element, `Expand ${TITLE}`)).toBe(expand);
    expect(frame.parentElement).toBe(surface.body);
    expect(frame.contentDocument).toBe(frameDocument);
    expect(draft.value).toBe("Unsaved draft");
    expect(document.activeElement).toBe(expand);
    expect(onClose).not.toHaveBeenCalled();
  });

  test("Escape on host chrome collapses the view without closing its frame", () => {
    const { surface, onClose } = setup();
    const { frame, frameDocument } = mountDraft(surface.body);
    const expand = button(surface.element, `Expand ${TITLE}`);
    expand.click();
    const revoke = button(surface.element, "Revoke access");
    revoke.focus();
    const escape = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    revoke.dispatchEvent(escape);
    expect(surface.displayMode()).toBe("inline");
    expect(escape.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(expand);
    expect(frame.parentElement).toBe(surface.body);
    expect(frame.contentDocument).toBe(frameDocument);
    expect(onClose).not.toHaveBeenCalled();
    expand.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(onClose).not.toHaveBeenCalled();
  });

  test("does not interpret iframe-owned Escape as a host collapse or close command", () => {
    const { surface, onClose } = setup();
    const { frame, draft } = mountDraft(surface.body);
    button(surface.element, `Expand ${TITLE}`).click();
    // Events inside an actual frame do not cross into its parent's document.
    draft.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(surface.displayMode()).toBe("expanded");
    // A synthetic iframe-target event must not become authority to collapse either.
    frame.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(surface.displayMode()).toBe("expanded");
    expect(onClose).not.toHaveBeenCalled();
  });

  test("keeps host controls from selecting, dragging or scrolling the spatial ancestor", () => {
    const { owner, surface } = setup();
    const events = ["click", "pointerdown", "wheel", "keydown"];
    const ancestor = vi.fn();
    for (const event of events) owner.addEventListener(event, ancestor);
    const expand = button(surface.element, `Expand ${TITLE}`);
    expand.click();
    expand.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    expand.dispatchEvent(new WheelEvent("wheel", { deltaY: 10, bubbles: true }));
    expand.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(ancestor).not.toHaveBeenCalled();
  });

  test("keeps Close and Revoke access as separate host actions", () => {
    const { surface, onClose, onRevoke } = setup();
    expect(document.activeElement).toBe(button(surface.element, "Close"));
    button(surface.element, "Close").click();
    expect(onClose).toHaveBeenCalledOnce();
    expect(onRevoke).not.toHaveBeenCalled();
    button(surface.element, "Revoke access").click();
    expect(onRevoke).toHaveBeenCalledOnce();
  });
});

describe("contextual view surface facts", () => {
  afterEach(() => { document.body.replaceChildren(); });

  test("stamps the kind and record facts on the article and exposes close and expand", () => {
    const owner = document.createElement("div");
    document.body.append(owner);
    const onClose = vi.fn();
    const surface = createContextualViewSurface({
      owner, title: TITLE, onClose, onRevoke: vi.fn(), focusOnOpen: false,
      kind: "record", record: { recordTypeId: "crm.account", recordId: "acc-1", revision: 4 },
    });
    expect(surface.element.dataset.viewKind).toBe("record");
    expect(surface.element.dataset.recordTypeId).toBe("crm.account");
    expect(surface.element.dataset.recordId).toBe("acc-1");
    expect(surface.element.dataset.recordRevision).toBe("4");
    surface.setExpanded(true);
    expect(surface.displayMode()).toBe("expanded");
    surface.setExpanded(false);
    expect(surface.displayMode()).toBe("inline");
    surface.close();
    expect(onClose).toHaveBeenCalledOnce();
    const plain = createContextualViewSurface({ owner, title: TITLE, onClose: vi.fn(), onRevoke: vi.fn(), focusOnOpen: false });
    expect(plain.element.dataset.viewKind).toBeUndefined();
  });
});
