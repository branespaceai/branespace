const UI_TOOLTIP_OPEN_EVENT = "branespace:ui-tooltip-open";
const UI_TOOLTIP_CLOSE_EVENT = "branespace:ui-tooltip-close";

export const UI_TOOLTIP_ATTRIBUTE = "data-ui-tooltip";

const DEFAULT_ENTER_DELAY_MS = 320;
const HIDE_DELAY_MS = 70;
const VIEWPORT_PADDING_PX = 8;
const ANCHOR_GAP_PX = 7;
const MAX_TOOLTIP_WIDTH_PX = 260;

let nextTooltipId = 0;

const describedElements = new WeakMap<HTMLElement, HTMLElement>();

export interface SetUiTooltipOptions {
  /**
   * The element whose accessible description should reference the tooltip.
   * This can differ from `element` when a focusable wrapper owns hover/focus
   * events for a disabled control.
   */
  readonly describedElement?: HTMLElement;
}

export interface BindUiTooltipsOptions {
  readonly enterDelayMs?: number | (() => number);
  readonly tooltipId?: string;
}

export interface UiTooltipBinding {
  readonly descriptionId: string;
  dispose(): void;
}

/**
 * Adds a tooltip label to an imperative DOM trigger. Native `title` hints are
 * removed so the shared tooltip remains the single visual explanation.
 */
export function setUiTooltip(
  element: HTMLElement,
  label: string,
  options: SetUiTooltipOptions = {},
): void {
  const normalizedLabel = label.trim();
  if (normalizedLabel === "") {
    element.removeAttribute(UI_TOOLTIP_ATTRIBUTE);
    describedElements.delete(element);
    return;
  }

  const describedElement = options.describedElement ?? element;
  element.setAttribute(UI_TOOLTIP_ATTRIBUTE, normalizedLabel);
  element.removeAttribute("title");
  describedElement.removeAttribute("title");

  if (describedElement === element) {
    describedElements.delete(element);
  } else {
    describedElements.set(element, describedElement);
  }
}

/**
 * Installs one delegated tooltip overlay for a stable root. Descendants may be
 * replaced freely; only the root listeners and the single overlay need an
 * explicit disposal.
 */
export function bindUiTooltips(
  root: HTMLElement,
  options: BindUiTooltipsOptions = {},
): UiTooltipBinding {
  const ownerDocument = root.ownerDocument;
  const ownerWindow = ownerDocument.defaultView;
  if (ownerWindow === null) {
    throw new Error("Cannot bind UI tooltips without a document window.");
  }

  const descriptionId =
    options.tooltipId ?? `ui-tooltip-overlay-${++nextTooltipId}`;
  const tooltip = ownerDocument.createElement("span");
  tooltip.id = descriptionId;
  tooltip.className = "ui-tooltip";
  tooltip.dataset.placement = "top";
  tooltip.dataset.theme = themeFor(root);
  tooltip.setAttribute("role", "tooltip");
  tooltip.setAttribute("aria-hidden", "true");
  tooltip.style.left = "-10000px";
  tooltip.style.top = "-10000px";
  tooltip.textContent = tooltipLabel(root) ?? "";
  overlayOwner(root).append(tooltip);

  let disposed = false;
  let visible = false;
  let externallyHidden = false;
  let activeAnchor: HTMLElement | undefined;
  let describedTargets: readonly HTMLElement[] = [];
  let pointerAnchor: HTMLElement | undefined;
  let focusAnchor: HTMLElement | undefined;
  let showTimer: number | undefined;
  let hideTimer: number | undefined;
  let animationFrame: number | undefined;

  const owns = (element: HTMLElement): boolean =>
    element === root || root.contains(element);

  const clearTimers = () => {
    if (showTimer !== undefined) ownerWindow.clearTimeout(showTimer);
    if (hideTimer !== undefined) ownerWindow.clearTimeout(hideTimer);
    showTimer = undefined;
    hideTimer = undefined;
  };

  const cancelPosition = () => {
    if (animationFrame !== undefined && animationFrame >= 0) {
      ownerWindow.cancelAnimationFrame(animationFrame);
    }
    animationFrame = undefined;
  };

  const setDescriptionTargets = (next: readonly HTMLElement[]) => {
    if (
      describedTargets.length === next.length &&
      describedTargets.every((element, index) => element === next[index])
    ) {
      return;
    }
    for (const element of describedTargets) {
      removeIdReference(element, "aria-describedby", descriptionId);
    }
    describedTargets = next;
    for (const element of describedTargets) {
      addIdReference(element, "aria-describedby", descriptionId);
    }
  };

  const positionTooltip = () => {
    if (!visible || activeAnchor === undefined || !owns(activeAnchor)) return;
    const anchorRect = activeAnchor.getBoundingClientRect();
    const visualViewport = ownerWindow.visualViewport;
    const viewportLeft = visualViewport?.offsetLeft ?? 0;
    const viewportTop = visualViewport?.offsetTop ?? 0;
    const viewportWidth =
      visualViewport?.width ??
      (ownerDocument.documentElement.clientWidth || ownerWindow.innerWidth);
    const viewportHeight =
      visualViewport?.height ??
      (ownerDocument.documentElement.clientHeight || ownerWindow.innerHeight);
    const viewportRight = viewportLeft + viewportWidth;
    const viewportBottom = viewportTop + viewportHeight;
    tooltip.style.maxWidth = `${Math.min(
      MAX_TOOLTIP_WIDTH_PX,
      Math.max(1, viewportWidth - 2 * VIEWPORT_PADDING_PX),
    )}px`;
    const tooltipRect = tooltip.getBoundingClientRect();
    const minimumLeft = viewportLeft + VIEWPORT_PADDING_PX;
    const minimumTop = viewportTop + VIEWPORT_PADDING_PX;
    const spaceAbove = anchorRect.top - minimumTop - ANCHOR_GAP_PX;
    const spaceBelow =
      viewportBottom -
      anchorRect.bottom -
      VIEWPORT_PADDING_PX -
      ANCHOR_GAP_PX;
    const placement =
      spaceAbove >= tooltipRect.height || spaceAbove >= spaceBelow
        ? "top"
        : "bottom";
    const desiredLeft =
      anchorRect.left + anchorRect.width / 2 - tooltipRect.width / 2;
    const maximumLeft = Math.max(
      minimumLeft,
      viewportRight - tooltipRect.width - VIEWPORT_PADDING_PX,
    );
    const desiredTop =
      placement === "top"
        ? anchorRect.top - tooltipRect.height - ANCHOR_GAP_PX
        : anchorRect.bottom + ANCHOR_GAP_PX;
    const maximumTop = Math.max(
      minimumTop,
      viewportBottom - tooltipRect.height - VIEWPORT_PADDING_PX,
    );

    tooltip.dataset.placement = placement;
    tooltip.style.left = `${clamp(desiredLeft, minimumLeft, maximumLeft)}px`;
    tooltip.style.top = `${clamp(desiredTop, minimumTop, maximumTop)}px`;
  };

  const schedulePosition = () => {
    cancelPosition();
    // The sentinel also makes synchronous requestAnimationFrame test doubles
    // leave no stale frame handle behind.
    animationFrame = -1;
    const requestedFrame = ownerWindow.requestAnimationFrame(() => {
      animationFrame = undefined;
      positionTooltip();
    });
    if (animationFrame !== undefined) animationFrame = requestedFrame;
  };

  const hideNow = (announceClose = false) => {
    const wasVisible = visible;
    clearTimers();
    cancelPosition();
    visible = false;
    tooltip.classList.remove("ui-tooltip--visible");
    tooltip.setAttribute("aria-hidden", "true");
    if (announceClose && wasVisible) {
      ownerDocument.dispatchEvent(
        new ownerWindow.CustomEvent<string>(UI_TOOLTIP_CLOSE_EVENT, {
          detail: descriptionId,
        }),
      );
    }
  };

  const resolveDescriptionTargets = (
    anchor: HTMLElement,
  ): readonly HTMLElement[] => {
    const candidate = describedElements.get(anchor);
    return candidate?.ownerDocument === ownerDocument &&
      candidate.isConnected &&
      candidate !== anchor
      ? [anchor, candidate]
      : [anchor];
  };

  const prepare = (anchor: HTMLElement, label: string) => {
    activeAnchor = anchor;
    // A modal tooltip is mounted inside the observed root so it shares the
    // dialog's top layer. Avoid generating a fresh child-list mutation when
    // the delegated observer reconciles that tooltip itself.
    if (tooltip.textContent !== label) tooltip.textContent = label;
    tooltip.dataset.theme = themeFor(anchor);
    const mount = overlayOwner(anchor);
    if (tooltip.parentElement !== mount) mount.append(tooltip);
    setDescriptionTargets(resolveDescriptionTargets(anchor));
  };

  const reveal = (anchor: HTMLElement, delay: number) => {
    const label = tooltipLabel(anchor);
    if (label === undefined || !owns(anchor)) return;
    externallyHidden = false;
    clearTimers();
    prepare(anchor, label);
    showTimer = ownerWindow.setTimeout(() => {
      showTimer = undefined;
      const currentLabel = tooltipLabel(anchor);
      if (disposed || currentLabel === undefined || !owns(anchor)) {
        hideNow();
        return;
      }
      prepare(anchor, currentLabel);
      ownerDocument.dispatchEvent(
        new ownerWindow.CustomEvent<string>(UI_TOOLTIP_OPEN_EVENT, {
          detail: descriptionId,
        }),
      );
      visible = true;
      tooltip.classList.add("ui-tooltip--visible");
      tooltip.setAttribute("aria-hidden", "false");
      schedulePosition();
    }, normalizeDelay(delay));
  };

  const conceal = () => {
    if (disposed) return;
    clearTimers();
    hideTimer = ownerWindow.setTimeout(() => {
      hideTimer = undefined;
      hideNow(true);
    }, HIDE_DELAY_MS);
  };

  const restorePreferredTooltip = () => {
    const preferred = focusAnchor ?? pointerAnchor;
    if (preferred === undefined) {
      conceal();
    } else {
      reveal(preferred, 0);
    }
  };

  const handlePointerOver = (event: PointerEvent) => {
    const anchor = eventAnchor(event, root);
    if (anchor === undefined || pointerAnchor === anchor) return;
    pointerAnchor = anchor;
    reveal(anchor, configuredDelay(options.enterDelayMs));
  };

  const handlePointerOut = (event: PointerEvent) => {
    const anchor = eventAnchor(event, root);
    if (
      anchor === undefined ||
      pointerAnchor !== anchor ||
      containsEventTarget(anchor, event.relatedTarget)
    ) {
      return;
    }
    pointerAnchor = undefined;
    restorePreferredTooltip();
  };

  const handleFocusIn = (event: FocusEvent) => {
    const anchor = eventAnchor(event, root);
    if (anchor === undefined) return;
    focusAnchor = anchor;
    reveal(anchor, 0);
  };

  const handleFocusOut = (event: FocusEvent) => {
    const anchor = eventAnchor(event, root);
    if (
      anchor === undefined ||
      focusAnchor !== anchor ||
      containsEventTarget(anchor, event.relatedTarget)
    ) {
      return;
    }
    focusAnchor = undefined;
    restorePreferredTooltip();
  };

  const handlePointerDown = (event: PointerEvent) => {
    if (eventAnchor(event, root) !== undefined) {
      externallyHidden = false;
      hideNow();
    }
  };

  const handleKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      externallyHidden = false;
      hideNow();
    }
  };

  const handleOtherTooltipOpen = (event: Event) => {
    if ((event as CustomEvent<string>).detail === descriptionId) return;
    externallyHidden =
      externallyHidden || visible || showTimer !== undefined;
    hideNow();
  };

  const handleOtherTooltipClose = (event: Event) => {
    if (
      (event as CustomEvent<string>).detail === descriptionId ||
      disposed ||
      visible ||
      !externallyHidden
    ) {
      return;
    }
    externallyHidden = false;
    const preferredAnchor = focusAnchor ?? pointerAnchor;
    if (
      preferredAnchor !== undefined &&
      owns(preferredAnchor) &&
      tooltipLabel(preferredAnchor) !== undefined
    ) {
      reveal(preferredAnchor, 0);
    }
  };

  const handleViewportChange = () => {
    if (visible) schedulePosition();
  };

  const reconcileSubtree = () => {
    if (
      pointerAnchor !== undefined &&
      (!owns(pointerAnchor) || tooltipLabel(pointerAnchor) === undefined)
    ) {
      pointerAnchor = undefined;
    }
    if (
      focusAnchor !== undefined &&
      (!owns(focusAnchor) ||
        tooltipLabel(focusAnchor) === undefined ||
        !containsEventTarget(focusAnchor, ownerDocument.activeElement))
    ) {
      focusAnchor = undefined;
    }
    if (activeAnchor === undefined) return;

    const label = owns(activeAnchor) ? tooltipLabel(activeAnchor) : undefined;
    const activeStillOwned =
      activeAnchor === focusAnchor || activeAnchor === pointerAnchor;
    if (label === undefined || !activeStillOwned) {
      const preferredAnchor = focusAnchor ?? pointerAnchor;
      externallyHidden = false;
      hideNow(preferredAnchor === undefined);
      setDescriptionTargets([]);
      activeAnchor = undefined;
      if (preferredAnchor !== undefined) reveal(preferredAnchor, 0);
      return;
    }

    prepare(activeAnchor, label);
    if (visible) schedulePosition();
  };

  root.addEventListener("pointerover", handlePointerOver);
  root.addEventListener("pointerout", handlePointerOut);
  root.addEventListener("pointerdown", handlePointerDown);
  root.addEventListener("focusin", handleFocusIn);
  root.addEventListener("focusout", handleFocusOut);
  ownerDocument.addEventListener("keydown", handleKeyDown);
  ownerDocument.addEventListener(UI_TOOLTIP_OPEN_EVENT, handleOtherTooltipOpen);
  ownerDocument.addEventListener(UI_TOOLTIP_CLOSE_EVENT, handleOtherTooltipClose);
  ownerWindow.addEventListener("resize", handleViewportChange);
  ownerWindow.addEventListener("scroll", handleViewportChange, true);
  ownerWindow.visualViewport?.addEventListener("resize", handleViewportChange);
  ownerWindow.visualViewport?.addEventListener("scroll", handleViewportChange);

  const themeOwner = root.closest<HTMLElement>(".product-shell");
  const mutationObserver = new ownerWindow.MutationObserver(reconcileSubtree);
  mutationObserver.observe(root, {
    attributeFilter:
      themeOwner === root
        ? [UI_TOOLTIP_ATTRIBUTE, "data-theme"]
        : [UI_TOOLTIP_ATTRIBUTE],
    attributes: true,
    childList: true,
    subtree: true,
  });
  if (themeOwner !== null && themeOwner !== root) {
    mutationObserver.observe(themeOwner, {
      attributeFilter: ["data-theme"],
      attributes: true,
    });
  }

  return {
    descriptionId,
    dispose() {
      if (disposed) return;
      disposed = true;
      externallyHidden = false;
      hideNow();
      mutationObserver.disconnect();
      root.removeEventListener("pointerover", handlePointerOver);
      root.removeEventListener("pointerout", handlePointerOut);
      root.removeEventListener("pointerdown", handlePointerDown);
      root.removeEventListener("focusin", handleFocusIn);
      root.removeEventListener("focusout", handleFocusOut);
      ownerDocument.removeEventListener("keydown", handleKeyDown);
      ownerDocument.removeEventListener(
        UI_TOOLTIP_OPEN_EVENT,
        handleOtherTooltipOpen,
      );
      ownerDocument.removeEventListener(
        UI_TOOLTIP_CLOSE_EVENT,
        handleOtherTooltipClose,
      );
      ownerWindow.removeEventListener("resize", handleViewportChange);
      ownerWindow.removeEventListener("scroll", handleViewportChange, true);
      ownerWindow.visualViewport?.removeEventListener(
        "resize",
        handleViewportChange,
      );
      ownerWindow.visualViewport?.removeEventListener(
        "scroll",
        handleViewportChange,
      );
      setDescriptionTargets([]);
      tooltip.remove();
      activeAnchor = undefined;
      pointerAnchor = undefined;
      focusAnchor = undefined;
    },
  };
}

function eventAnchor(event: Event, root: HTMLElement): HTMLElement | undefined {
  const ownerWindow = root.ownerDocument.defaultView;
  if (ownerWindow === null) return undefined;
  const eventElement = event
    .composedPath()
    .find((value): value is HTMLElement =>
      isHTMLElement(value, ownerWindow),
    );
  const candidate = eventElement?.closest<HTMLElement>(
    `[${UI_TOOLTIP_ATTRIBUTE}]`,
  );
  if (candidate === null || candidate === undefined) return undefined;
  return candidate === root || root.contains(candidate) ? candidate : undefined;
}

function isHTMLElement(
  value: EventTarget,
  ownerWindow: Window & typeof globalThis,
): value is HTMLElement {
  return value instanceof ownerWindow.HTMLElement;
}

function containsEventTarget(
  owner: HTMLElement,
  target: EventTarget | null,
): boolean {
  const ownerWindow = owner.ownerDocument.defaultView;
  return (
    ownerWindow !== null &&
    target instanceof ownerWindow.Node &&
    owner.contains(target)
  );
}

function tooltipLabel(element: HTMLElement): string | undefined {
  const label = element.getAttribute(UI_TOOLTIP_ATTRIBUTE)?.trim();
  return label === undefined || label === "" ? undefined : label;
}

function overlayOwner(anchor: HTMLElement): HTMLElement {
  return (
    anchor.closest<HTMLDialogElement>("dialog") ??
    anchor.ownerDocument.body ??
    anchor.ownerDocument.documentElement
  );
}

function themeFor(anchor: HTMLElement): string {
  return anchor.closest<HTMLElement>(".product-shell")?.dataset.theme ?? "dark";
}

function configuredDelay(value: BindUiTooltipsOptions["enterDelayMs"]): number {
  return normalizeDelay(typeof value === "function" ? value() : value);
}

function normalizeDelay(value: number | undefined): number {
  return Number.isFinite(value)
    ? Math.max(0, value ?? 0)
    : DEFAULT_ENTER_DELAY_MS;
}

function clamp(value: number, minimum: number, maximum: number): number {
  return Math.min(Math.max(minimum, value), maximum);
}

function addIdReference(
  element: HTMLElement,
  attribute: "aria-describedby",
  id: string,
): void {
  const references = idReferences(element, attribute);
  if (!references.includes(id)) references.push(id);
  element.setAttribute(attribute, references.join(" "));
}

function removeIdReference(
  element: HTMLElement,
  attribute: "aria-describedby",
  id: string,
): void {
  const references = idReferences(element, attribute).filter(
    (reference) => reference !== id,
  );
  if (references.length === 0) {
    element.removeAttribute(attribute);
  } else {
    element.setAttribute(attribute, references.join(" "));
  }
}

function idReferences(
  element: HTMLElement,
  attribute: "aria-describedby",
): string[] {
  return (element.getAttribute(attribute) ?? "")
    .split(/\s+/)
    .filter((reference) => reference !== "");
}
