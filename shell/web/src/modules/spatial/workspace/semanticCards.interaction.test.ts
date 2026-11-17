import "./spatialSurfaceFixtures";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { bindUiTooltips } from "../../../host/ui/tooltipOverlay";
import { feedbackControls } from "../records/feedbackControls";
import {
  containsRect,
  disposables,
  domRect,
  flushMicrotasks,
  inlineCardRect,
  installResizeObserver,
  intersectsRect,
  mediaQuery,
  mockRect,
  mountNeighborhoodSurface,
  neighborhoodWithRelatedTargets,
  neighborhoodWithTwoTargets,
  overlapRatio,
  pagedNeighborhoodWithRelatedTargets,
  setupSpatialSurfaceFixtures,
  validNeighborhood,
  wholeConversationNeighborhoodWithOldSource,
} from "./spatialSurfaceFixtures";

describe("Spatial semantic surface interaction", () => {
  setupSpatialSurfaceFixtures();

  test("opens a reader card menu without navigating and releases it when the source becomes stale", async () => {
    const { container, navigateToTarget, setFreshness } = await mountNeighborhoodSurface(validNeighborhood());
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    card.hidden = false;
    container.querySelector<HTMLElement>(".spatial-reader-semantic-layer")!.hidden = false;
    const trigger = card.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
    trigger.focus();
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const menu = document.getElementById(trigger.getAttribute("aria-controls")!);
    expect(menu?.textContent).toContain("Open conversation");
    expect(navigateToTarget).not.toHaveBeenCalled();
    setFreshness("refreshing");
    await vi.waitFor(() => expect(menu?.isConnected).toBe(false));
    expect(navigateToTarget).not.toHaveBeenCalled();
  });

  test("message cards stretch in place, retain width through filtering and reranking, and never navigate", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
      queueMicrotask(() => callback(performance.now()));
      return ++frame;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const base = neighborhoodWithTwoTargets();
    const initial = { ...base, edges: base.edges.map(edge => ({ ...edge, relevanceScores: [{
      value: String(edge.score), metric: "cosine_similarity" as const,
      rankingSpaceId: "test.space", rankingSpaceDigest: `sha256:${"a".repeat(64)}`,
      scoreSemanticsId: "test.cosine", scoreSemanticsDigest: `sha256:${"b".repeat(64)}`,
    }] })) };
    const { container, readerRoot, navigateToTarget, setNeighborhood } = await mountNeighborhoodSurface(initial);
    mockRect(container.querySelector<HTMLElement>(".spatial-field")!, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    const [first, second] = [...container.querySelectorAll<HTMLElement>(".spatial-reader-semantic-card")];
    const size = first!.querySelector<HTMLButtonElement>(".particle-size__trigger")!;
    const content = first!.querySelector(".spatial-reader-semantic-card__open");
    expect(size.closest(".particle-size")?.nextElementSibling?.className).toBe("particle-menu");
    const resize = async (label: string) => {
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
      await flushMicrotasks();
    };
    await resize("Wide");
    expect(first!.style.gridColumn).toBe("1 / -1");
    expect(Number.parseInt(second!.style.gridRow)).toBeGreaterThan(Number.parseInt(first!.style.gridRow));
    await vi.waitFor(() => expect(document.activeElement).toBe(size));
    expect(first!.querySelector(".spatial-reader-semantic-card__open")).toBe(content);
    expect(navigateToTarget).not.toHaveBeenCalled();

    // Local filtering hides a card without resetting its chosen width.
    const slider = container.querySelector<HTMLElement>('.spatial-reader-semantic-filter [role="slider"]')!;
    slider.focus();
    slider.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true, cancelable: true }));
    await flushMicrotasks();
    expect(slider.getAttribute("aria-valuenow")).toBe("1");
    expect(first!.hidden).toBe(true);
    slider.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true, cancelable: true }));
    await flushMicrotasks();
    expect(first!.hidden).toBe(false);
    expect(first!.style.gridColumn).toBe("1 / -1");
    const reranked = { ...initial, edges: [...initial.edges].reverse().map((edge, index) =>
      ({ ...edge, rank: index + 1, score: 0.9 - index / 10 })) };
    setNeighborhood(reranked);
    await flushMicrotasks();
    expect([...container.querySelectorAll(".spatial-reader-semantic-card")]).toEqual([second, first]);
    expect(first!.dataset.particleSize).toBe("wide");
    expect(first!.style.gridColumn).toBe("1 / -1");
    await resize("Regular");
    expect(first!.style.gridColumn).toBe("2");
    expect(first!.style.gridRow).toBe(second!.style.gridRow);
    expect(navigateToTarget).not.toHaveBeenCalled();
    // The card face holds no age or score; its menu's note states both, with the strongest
    // cosine score the grid holds.
    expect(first!.querySelector(".spatial-reader-semantic-card__source")).toBeNull();
    const more = first!.querySelector<HTMLButtonElement>(".particle-menu__trigger")!;
    more.focus();
    more.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    const note = await vi.waitFor(() => {
      const text = document.querySelector('[role="menu"] .particle-menu__note')?.textContent;
      expect(text).toBeDefined();
      return text!;
    });
    expect(note).toMatch(/^Written .+ · Relevance -?\d\.\d\d$/u);
    document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="menu"]')).toBeNull());
  });

  test("keeps retained particle controls visible and focused across refreshes and real reordering", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    const initial = neighborhoodWithTwoTargets();
    const { container, readerRoot, composerRoot, message, setNeighborhood, setFreshness } =
      await mountNeighborhoodSurface(initial);
    mockRect(container.querySelector<HTMLElement>(".spatial-field")!, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    const layer = container.querySelector<HTMLElement>(".spatial-reader-semantic-layer")!;
    const cards = [...layer.querySelectorAll<HTMLElement>(".spatial-reader-semantic-card")];
    const feedbackLifetime = new AbortController();
    disposables.push({ dispose: () => feedbackLifetime.abort() });
    const feedback = feedbackControls({
      signal: feedbackLifetime.signal,
      subject: () => ({ kind: "context_usefulness",
        context: { authorityId: "fixture", braneId: "focus", versionId: "1" },
        target: { authorityId: "fixture", braneId: "target", versionId: "1" } }),
      operations: () => ({ inspectFeedback: async () => ({ direction: 1, strength: 2, revision: 1 }), setFeedback: vi.fn() }),
    });
    cards[0]!.querySelector(".spatial-feedback")!.replaceWith(feedback);
    await flushMicrotasks();
    const control = feedback.querySelector<HTMLButtonElement>("button")!;
    expect(cards.every(card => !card.hidden && !card.inert)).toBe(true);
    control.focus();
    const records: MutationRecord[] = [];
    const observer = new MutationObserver(changes => records.push(...changes));
    observer.observe(layer, { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden"] });
    setNeighborhood({ ...initial });
    expect(cards[0]!.hidden).toBe(false);
    expect(layer.hidden).toBe(false);
    expect(document.activeElement).toBe(control);
    await flushMicrotasks();
    expect(layer.querySelector(".spatial-feedback > button")).toBe(control);
    expect(document.activeElement).toBe(control);
    expect(records.filter(record => record.type === "attributes" &&
      (record.target === layer || cards.includes(record.target as HTMLElement)))).toHaveLength(0);
    expect(records.flatMap(record => [...record.removedNodes]).filter(node =>
      cards.includes(node as HTMLElement))).toHaveLength(0);
    observer.disconnect();

    // A changed rank really moves cards. Restore only the same retained control
    // after final visibility is known, without synthesizing another click.
    const reranked = { ...initial, edges: [...initial.edges].reverse().map((edge, index) =>
      ({ ...edge, rank: index + 1, score: 1 - index / 10 })) };
    setNeighborhood(reranked);
    await flushMicrotasks();
    expect([...layer.querySelectorAll(".spatial-reader-semantic-card")]).toEqual([...cards].reverse());
    expect(document.activeElement).toBe(control);
    expect(control.closest<HTMLElement>(".spatial-reader-semantic-card")!.hidden).toBe(false);

    const removedId = cards[0]!.dataset.spatialBraneId;
    setNeighborhood({ ...reranked,
      nodes: reranked.nodes.filter(node => node.braneId !== removedId),
      edges: reranked.edges.filter(edge => edge.targetBraneId !== removedId),
    });
    await flushMicrotasks();
    expect(control.isConnected).toBe(false);
    expect(document.activeElement).not.toBe(control);
    const remaining = cards[1]!.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")!;
    remaining.focus();
    const refocus = vi.spyOn(remaining, "focus");
    setFreshness("refreshing");
    await flushMicrotasks();
    expect(cards[1]!.hidden).toBe(false);
    expect(cards[1]!.inert).toBe(true);
    const state = cards[1]!.querySelector<HTMLElement>(".spatial-reader-semantic-card__state")!;
    expect(state.hidden).toBe(false);
    expect(state.textContent).toBe("Updating…");
    expect(refocus).not.toHaveBeenCalled();
    setFreshness("degraded");
    await flushMicrotasks();
    expect(cards[1]!.hidden).toBe(false);
    expect(state.hidden).toBe(false);
    expect(state.textContent).toBe("Stale · actions paused");
    setFreshness("current");
    await flushMicrotasks();
    expect(state.hidden).toBe(true);
    expect(cards[1]!.inert).toBe(false);
  });

  test.each([
    ["a 280-code-point excerpt that Core cut", "x".repeat(279) + "y", true],
    ["a complete 279-code-point excerpt", "x".repeat(279), false],
    ["a complete excerpt of 140 emoji (280 UTF-16 units)", String.fromCodePoint(0x1f389).repeat(140), false],
  ])("marks %s only when Core cut it", async (_name, summary, cut) => {
    const base = validNeighborhood();
    const projection = { ...base, nodes: base.nodes.map(node => node.isFocus ? node : { ...node, summary }) };
    const { container } = await mountNeighborhoodSurface(projection);
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    expect(card.querySelector(".spatial-reader-semantic-card__title")?.textContent).toBe("Related answer");
    expect(card.querySelector(".spatial-reader-semantic-card__summary")?.textContent)
      .toBe(cut ? `${summary}…` : summary);
  });

  test("lets a card's bold lead reach its sentence end instead of stopping mid-phrase", async () => {
    const base = validNeighborhood();
    const excerpt = "I created a short PDF summary of the picture's three-panel scene and its themes of " +
      "disorientation and dread. Download the PDF summary";
    const projection = { ...base, nodes: base.nodes.map(node => node.isFocus ? node : { ...node, title: excerpt, summary: excerpt }) };
    const { container } = await mountNeighborhoodSurface(projection);
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    expect(card.querySelector(".spatial-reader-semantic-card__title")?.textContent)
      .toBe("I created a short PDF summary of the picture's three-panel scene and its themes of disorientation and dread.");
    expect(card.querySelector(".spatial-reader-semantic-card__summary")?.textContent).toBe("Download the PDF summary");
  });

  test("discloses particle type on keyboard focus without navigating and avoids duplicate snippets", async () => {
    const base = validNeighborhood();
    const projection = { ...base, nodes: base.nodes.map(node => node.isFocus ? node :
      { ...node, title: "Hello", summary: "Hello" }) };
    const { container, navigateToTarget } = await mountNeighborhoodSurface(projection);
    const binding = bindUiTooltips(container, { enterDelayMs: 0 });
    disposables.push(binding);
    const card = container.querySelector<HTMLElement>(".spatial-reader-semantic-card")!;
    const open = card.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")!;
    expect(card.querySelector<HTMLElement>(".spatial-reader-semantic-card__summary")!.hidden).toBe(true);
    // This focused disclosure check does not exercise viewport geometry.
    card.hidden = false;
    open.focus();
    await vi.waitFor(() => expect(document.getElementById(binding.descriptionId)?.getAttribute("aria-hidden")).toBe("false"));
    expect(document.getElementById(binding.descriptionId)?.textContent).toContain("Assistant message");
    expect(open.getAttribute("aria-describedby")).toContain(binding.descriptionId);
    expect(navigateToTarget).not.toHaveBeenCalled();
    open.click();
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledOnce();
  });

  test("leaves ordinary reader actions pointer-transparent in normal motion", async () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => mediaQuery(query, false)),
    );
    const { container, navigateToTarget } = await mountNeighborhoodSurface(
      validNeighborhood(),
    );
    const message = document.querySelector("article");
    const underlyingAction = document.createElement("button");
    underlyingAction.textContent = "Open source";
    message?.append(underlyingAction);
    const action = vi.fn();
    underlyingAction.addEventListener("click", action);
    const click = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      clientX: 320,
      clientY: 220,
    });

    expect(underlyingAction.dispatchEvent(click)).toBe(true);
    expect(click.defaultPrevented).toBe(false);
    expect(action).toHaveBeenCalledOnce();
    expect(navigateToTarget).not.toHaveBeenCalled();
    expect(
      container.querySelector<HTMLElement>(".spatial-enhancement")?.dataset
        .readerSemanticNavigation,
    ).toBe("semantic-cards");
  });

  test("shows accessible deterministic semantic-card clusters when acceleration is unavailable", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    const resize = installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const {
      container,
      navigateToTarget,
      readerRoot,
      composerRoot,
      message,
      setFreshness,
    } = await mountNeighborhoodSurface(neighborhoodWithTwoTargets());
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const sessionBar = document.createElement("nav");
    sessionBar.className = "agentic-session-bar";
    const action = document.createElement("button");
    action.textContent = "Open source";
    sessionBar.append(action);
    readerRoot.append(sessionBar);

    const viewport = domRect(0, 0, 1000, 700);
    const messageBounds = domRect(300, 180, 400, 120);
    const composerBounds = domRect(250, 540, 500, 140);
    const actionBounds = domRect(780, 205, 80, 40);
    const contentColumnBounds = domRect(250, 0, 500, viewport.height);
    mockRect(field, viewport);
    mockRect(readerRoot, viewport);
    mockRect(message, messageBounds);
    mockRect(composerRoot, composerBounds);
    mockRect(action, actionBounds);
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(container.querySelector(".spatial-three-canvas")).toBeNull();
    const mode = container.querySelector<HTMLButtonElement>(
      ".spatial-control--primary",
    );
    const status = document.querySelector<HTMLElement>(".spatial-status");
    expect(mode?.disabled).toBe(true);
    expect(mode?.textContent).toBe("Spatial unavailable");
    expect(mode?.getAttribute("aria-pressed")).toBe("false");
    expect(mode?.getAttribute("aria-label")).toBe(
      "Semantic 3D spatial perspective",
    );
    expect(mode?.getAttribute("aria-description")).toContain(
      "WebGL or WebGPU acceleration is unavailable",
    );
    expect(status?.dataset.rendererState).toBe("reader-only");
    expect(status?.hidden).toBe(true);
    expect(status?.textContent).toBe("");
    expect(status?.textContent).not.toContain("Full spatial");
    mode?.click();
    expect(
      container.querySelector(".spatial-enhancement")?.classList.contains(
        "spatial-enhancement--full",
      ),
    ).toBe(false);
    expect(readerRoot.hidden).toBe(false);
    expect(composerRoot.hidden).toBe(false);
    for (const label of [
      "Layout: sphere",
      "Rotate left",
      "Rotate right",
      "Zoom out",
      "Zoom in",
    ]) {
      expect(
        [...container.querySelectorAll<HTMLButtonElement>("button")].find(
          (button) => button.textContent === label,
        )?.hidden,
      ).toBe(true);
    }
    const layer = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-layer",
    );
    expect(layer?.hidden).toBe(false);
    const cards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(cards).toHaveLength(2);
    expect(cards.map((card) => [
      card.querySelector(".spatial-reader-semantic-card__open")?.getAttribute("data-ui-tooltip")?.split(" · ")[0],
      card.querySelector(".spatial-reader-semantic-card__title")?.textContent,
      card.querySelector(".spatial-reader-semantic-card__summary")?.textContent,
    ])).toEqual([
      [
        "Assistant message",
        "Related answer",
        "A prior conversation about John von Neumann.",
      ],
      [
        "User message",
        "Related question",
        "A second prior conversation about John von Neumann.",
      ],
    ]);
    const cardBounds = cards.map((card) => inlineCardRect(card, viewport));
    for (const [index, card] of cards.entries()) {
      expect(card.tagName).toBe("ARTICLE");
      expect(card.querySelector(".spatial-reader-semantic-card__type")?.textContent).toBe("");
      expect(card.querySelector(".spatial-reader-semantic-card__type .br-icon")).not.toBeNull();
      expect(card.querySelector(".spatial-reader-semantic-card__open")?.getAttribute("aria-label"))
        .toBe(card.getAttribute("aria-label"));
      expect(card.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")?.tabIndex).toBe(0);
      expect(card.getAttribute("aria-hidden")).toBeNull();
      expect(getComputedStyle(card).pointerEvents).toBe("auto");
      expect(cardBounds[index]?.width).toBeGreaterThanOrEqual(136);
      expect(cardBounds[index]?.width).toBeLessThanOrEqual(196);
      expect(containsRect(viewport, cardBounds[index]!)).toBe(true);
      expect(intersectsRect(cardBounds[index]!, messageBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, composerBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, actionBounds)).toBe(false);
      expect(intersectsRect(cardBounds[index]!, contentColumnBounds)).toBe(false);
      expect(card.dataset.spatialDepthBand).toBe(
        index === 0 ? "near" : "middle",
      );
      expect(card.style.getPropertyValue("--spatial-reader-depth")).not.toBe("");
      expect(card.style.getPropertyValue("--spatial-reader-opacity")).not.toBe("");
    }
    expect(new Set(cards.map((card) => card.dataset.spatialAnchorId))).toEqual(
      new Set(["brane-current"]),
    );
    expect(cards.map((card) => card.dataset.spatialClusterIndex)).toEqual([
      "0",
      "1",
    ]);
    expect(cards[0]?.style.getPropertyValue("--spatial-reader-opacity")).toBe(
      "0.98",
    );
    expect(cards[1]?.style.getPropertyValue("--spatial-reader-opacity")).toBe(
      "0.38",
    );
    expect(intersectsRect(cardBounds[0]!, cardBounds[1]!)).toBe(true);
    expect(overlapRatio(cardBounds[0]!, cardBounds[1]!)).toBeGreaterThan(0.8);
    const inspector = container.querySelector<HTMLElement>(
      ".spatial-inspector",
    );
    expect(inspector?.hidden).toBe(true);
    cards[0]?.dispatchEvent(new MouseEvent("mouseenter"));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "true")).toBe(true);
    expect(cards[0]?.dataset.spatialPreviewed).toBe("true");
    expect(cards[1]?.dataset.spatialPreviewed).toBe("false");
    expect(
      cards[0]?.querySelector(".spatial-reader-semantic-card__details")
        ?.textContent,
    ).toContain("Roleassistant");
    expect(inspector?.hidden).toBe(true);
    expect(
      cards[1]?.style.getPropertyValue("--spatial-reader-expanded-x"),
    ).not.toBe("0px");
    cards[0]?.dispatchEvent(new MouseEvent("mouseleave"));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "false")).toBe(true);
    expect(cards.every((card) => card.dataset.spatialPreviewed === "false")).toBe(true);
    cards[1]?.focus();
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "true")).toBe(true);
    expect(cards[1]?.dataset.spatialPreviewed).toBe("true");
    cards[1]?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(cards.every((card) => card.dataset.spatialClusterExpanded === "false")).toBe(true);
    expect(cards.every((card) => card.dataset.spatialPreviewed === "false")).toBe(true);
    expect(document.activeElement).toBe(cards[1]);
    cards[0]?.querySelector<HTMLButtonElement>(".spatial-reader-semantic-card__open")?.click();
    await flushMicrotasks();
    expect(navigateToTarget).toHaveBeenCalledOnce();
    expect(navigateToTarget).toHaveBeenCalledWith({
      sessionId: "session-related",
      messageBraneId: "brane-related",
      turnId: "turn-related",
    });

    const expandedComposerBounds = domRect(
      0,
      Math.max(0, cardBounds[0]!.top - 8),
      viewport.width,
      viewport.bottom - Math.max(0, cardBounds[0]!.top - 8),
    );
    mockRect(composerRoot, expandedComposerBounds);
    expect(resize.has(composerRoot)).toBe(true);
    resize.get(composerRoot)?.();
    await flushMicrotasks();
    const reflowedCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(reflowedCards).toHaveLength(0);

    setFreshness("degraded");
    expect(layer?.hidden).toBe(true);
    expect(
      container.querySelectorAll(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ).toHaveLength(0);
    expect(
      container.querySelector<HTMLButtonElement>(
        ".spatial-alternative__item",
      )?.disabled,
    ).toBe(true);
  });

  test("uses a non-overlapping semantic grid when the field and reader are split", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(neighborhoodWithTwoTargets());
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const semanticFieldBounds = domRect(0, 0, 560, 720);
    const readerBounds = domRect(560, 0, 560, 720);
    mockRect(field, semanticFieldBounds);
    mockRect(readerRoot, readerBounds);
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    const layer = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-layer",
    );
    const cards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(root?.dataset.readerLayout).toBe("grid");
    expect(layer?.getAttribute("aria-label")).toBe("Semantic neighborhood");
    expect(layer?.style.gridTemplateColumns).toBe(
      "repeat(2, minmax(0, 1fr))",
    );
    expect(cards).toHaveLength(2);
    expect(cards.map((card) => card.style.gridColumn)).toEqual(["1", "2"]);
    expect(cards.every((card) => card.style.order === "")).toBe(true);
    expect(
      cards.map((card) =>
        card.querySelector(".spatial-reader-semantic-card__title")?.textContent
      ),
    ).toEqual(["Related answer", "Related question"]);
    expect(
      cards.every((card) =>
        card.style.left === "" &&
        card.style.top === "" &&
        card.style.width === "" &&
        card.style.height === ""
      ),
    ).toBe(true);
    expect(cards.map((card) => card.dataset.spatialClusterCount)).toEqual([
      "1",
      "1",
    ]);
    expect(cards.every((card) => card.dataset.spatialDepthBand === "near"))
      .toBe(true);

    mockRect(field, domRect(0, 0, 500, 720));
    mockRect(readerRoot, domRect(500, 0, 620, 720));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(root?.dataset.readerLayout).toBe("grid");
    expect(layer?.style.gridTemplateColumns).toBe(
      "repeat(1, minmax(0, 1fr))",
    );
    expect(cards.map((card) => card.style.gridColumn)).toEqual(["1", "1"]);

    mockRect(field, domRect(0, 0, 1120, 720));
    mockRect(readerRoot, domRect(0, 0, 1120, 720));
    mockRect(message, domRect(360, 180, 400, 120));
    mockRect(composerRoot, domRect(300, 540, 520, 140));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(root?.dataset.readerLayout).toBe("ambient");
    expect(cards.every((card) => card.style.order === "")).toBe(true);
  });

  test("keeps an old whole-conversation topic target visible after a recent acknowledgement", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const oldTopic = document.createElement("article");
    const recentAcknowledgement = document.createElement("article");
    const getItems = vi.fn((requiredSourceBraneIds: readonly string[] = []) => [
      ...(requiredSourceBraneIds.includes("brane-old-topic")
        ? [{
            id: "message-old-topic",
            braneId: "brane-old-topic",
            type: "agent.session.message",
            role: "user" as const,
            title: "Original topic",
            summary: "Discuss John von Neumann's work.",
            element: oldTopic,
          }]
        : []),
      {
        id: "message-recent-acknowledgement",
        braneId: "brane-recent-acknowledgement",
        type: "agent.session.message",
        role: "assistant" as const,
        title: "Recent response",
        summary: "You're welcome.",
        element: recentAcknowledgement,
      },
    ]);
    const { container, readerRoot, composerRoot } =
      await mountNeighborhoodSurface(
        wholeConversationNeighborhoodWithOldSource(),
        "brane-recent-acknowledgement",
        undefined,
        async () => ({ files: [], media: [] }),
        false,
        true,
        false,
        false,
        undefined,
        getItems,
      );
    readerRoot.append(oldTopic, recentAcknowledgement);
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(field, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    mockRect(oldTopic, domRect(650, -900, 380, 120));
    mockRect(recentAcknowledgement, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    expect(getItems).toHaveBeenCalledWith(["brane-old-topic"]);
    const card = container.querySelector<HTMLElement>(
      '.spatial-reader-semantic-card[data-spatial-brane-id="brane-related-topic"]',
    );
    expect(card?.hidden).toBe(false);
    expect(card?.dataset.spatialAnchorId).toBe("brane-old-topic");
    expect(
      card?.querySelector(".spatial-reader-semantic-card__title")?.textContent,
    ).toBe("Earlier related discussion");
  });

  test("reveals a measured rank-ordered masonry wall one viewport at a time", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const targetIds = Array.from({ length: 20 }, (_, index) => `target-${index + 1}`);
    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(neighborhoodWithRelatedTargets(targetIds));
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    const allCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card",
      ),
    ];
    allCards.forEach((card, index) => {
      Object.defineProperty(card, "scrollHeight", {
        configurable: true,
        value: index % 2 === 0 ? 120 : 220,
      });
    });
    mockRect(field, domRect(0, 0, 560, 720));
    mockRect(readerRoot, domRect(560, 0, 560, 720));
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 540, 460, 140));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const rankedTitles = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card .spatial-reader-semantic-card__title",
      ),
    ].map((title) => title.textContent);
    expect(rankedTitles).toEqual(
      Array.from({ length: 20 }, (_, index) => `Related ${index + 1}`),
    );
    const initiallyVisible = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    expect(initiallyVisible.length).toBeGreaterThan(6);
    expect(initiallyVisible.length).toBeLessThan(20);
    expect(new Set(initiallyVisible.map((card) => card.style.gridRow)).size)
      .toBeGreaterThan(2);
    expect(initiallyVisible.some((card) => card.style.gridRow.endsWith("span 11")))
      .toBe(true);
    expect(initiallyVisible.some((card) => card.style.gridRow.endsWith("span 19")))
      .toBe(true);

    const focusedCard = initiallyVisible[0];
    if (focusedCard === undefined) throw new Error("Missing visible semantic card.");
    focusedCard.focus();
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(document.activeElement).toBe(focusedCard);

    const count = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-count",
    );
    const more = container.querySelector<HTMLButtonElement>(
      ".spatial-reader-semantic-more",
    );
    if (more === null) throw new Error("Missing semantic disclosure control.");
    const tooltipBinding = bindUiTooltips(container, { enterDelayMs: 0 });
    disposables.push(tooltipBinding);
    expect(count?.getAttribute("role")).toBe("status");
    expect(count?.getAttribute("aria-live")).toBe("polite");
    expect(count?.textContent).toBe(
      `${initiallyVisible.length} shown · 20 loaded`,
    );
    expect(count?.getAttribute("aria-label")).toBe(`Showing ${initiallyVisible.length} of 20 loaded related objects`);
    expect(more.getAttribute("aria-label")).toBe("Show more related objects");
    expect(more.querySelector("svg")).not.toBeNull();
    expect(more.getAttribute("aria-controls")).toBe(
      container.querySelector(".spatial-reader-semantic-layer")?.id,
    );
    more.focus();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(more.getAttribute("data-ui-tooltip")).toBe("Show more related objects");
    expect(
      document.querySelector<HTMLElement>(`#${tooltipBinding.descriptionId}`)
        ?.getAttribute("aria-hidden"),
    ).toBe("false");
    more.click();
    await flushMicrotasks();

    const nextVisibleCount = container.querySelectorAll(
      ".spatial-reader-semantic-card:not([hidden])",
    ).length;
    expect(nextVisibleCount).toBeGreaterThan(initiallyVisible.length);
    expect(document.activeElement).toBe(more);

    const revealedCards = [
      ...container.querySelectorAll<HTMLElement>(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ];
    mockRect(field, domRect(0, 0, 560, 300));
    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();
    expect(revealedCards.every((card) => !card.hidden)).toBe(true);
    expect(document.activeElement).toBe(more);

    for (
      let page = 0;
      page < 10 && more.getAttribute("aria-disabled") !== "true";
      page += 1
    ) {
      more.focus();
      more.click();
      await flushMicrotasks();
    }
    expect(more.hidden).toBe(true);
    expect(more.getAttribute("aria-disabled")).toBe("true");
    expect(count?.textContent).toBe("20 related items");
    expect(document.activeElement).toBe(count);
  });

  test("loads a continuation only after every currently loaded card is revealed", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
    let finishLoad: (loaded: boolean) => void = () => {};
    const loadMore = vi.fn(() => new Promise<boolean>(resolve => { finishLoad = resolve; }));
    const { container, readerRoot, composerRoot, message } =
      await mountNeighborhoodSurface(
        pagedNeighborhoodWithRelatedTargets(
          Array.from({ length: 8 }, (_, index) => `target-${index + 1}`),
          "cursor-page-2",
        ),
        "brane-current",
        undefined,
        undefined,
        false,
        true,
        false,
        false,
        loadMore,
      );
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(field, domRect(0, 0, 560, 240));
    mockRect(readerRoot, domRect(560, 0, 560, 360));
    mockRect(message, domRect(650, 180, 380, 120));
    mockRect(composerRoot, domRect(610, 300, 460, 60));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const more = container.querySelector<HTMLButtonElement>(
      ".spatial-reader-semantic-more",
    );
    const count = container.querySelector<HTMLElement>(
      ".spatial-reader-semantic-count",
    );
    if (more === null) throw new Error("Missing semantic disclosure control.");
    const initiallyVisible = container.querySelectorAll(
      ".spatial-reader-semantic-card:not([hidden])",
    ).length;
    expect(initiallyVisible).toBeLessThan(8);
    expect(count?.textContent).toBe(
      `${initiallyVisible} shown · 8 loaded`,
    );
    expect(count?.getAttribute("aria-label")).toBe(`Showing ${initiallyVisible} of 8 loaded related objects; more available`);
    expect(more.getAttribute("aria-label")).toBe("Show more related objects");
    expect(more.dataset.action).toBe("reveal");
    expect(more.getAttribute("aria-disabled")).toBe("false");

    more.click();
    await flushMicrotasks();
    expect(loadMore).not.toHaveBeenCalled();
    for (
      let reveal = 0;
      reveal < 8 && more.dataset.action === "reveal";
      reveal += 1
    ) {
      more.click();
      await flushMicrotasks();
    }
    expect(more.getAttribute("aria-label")).toBe("Load more related objects");
    expect(more.dataset.action).toBe("load");

    more.click();
    await flushMicrotasks();
    expect(loadMore).toHaveBeenCalledTimes(1);
    expect(more.hidden).toBe(false);
    expect(more.getAttribute("aria-label")).toBe("Loading more related objects…");
    expect(more.getAttribute("aria-busy")).toBe("true");
    more.click();
    expect(loadMore).toHaveBeenCalledTimes(1);
    finishLoad(true);
    await flushMicrotasks();
    expect(more.getAttribute("aria-label")).toBe("Load more related objects");
  });

  test("leaves an empty split field blank without fabricating semantic cards", async () => {
    vi.stubGlobal("WebGLRenderingContext", undefined);
    vi.stubGlobal("navigator", {});
    installResizeObserver();
    let frame = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => {
      const id = ++frame;
      queueMicrotask(() => callback(performance.now()));
      return id;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const { container, readerRoot } = await mountNeighborhoodSurface(
      null,
      "brane-current",
      undefined,
      undefined,
      false,
      false,
    );
    const field = container.querySelector<HTMLElement>(".spatial-field");
    if (field === null) throw new Error("Spatial field was not mounted.");
    mockRect(container.querySelector<HTMLElement>(".spatial-enhancement")!, domRect(0, 0, 52, 720));
    mockRect(field, domRect(0, 0, 0, 0));
    mockRect(readerRoot, domRect(52, 0, 1068, 720));

    window.dispatchEvent(new Event("resize"));
    await flushMicrotasks();

    const root = container.querySelector<HTMLElement>(".spatial-enhancement");
    expect(root?.dataset.readerLayout).toBe("grid");
    expect(container.querySelector(".spatial-reader-semantic-empty")).toBeNull();
    expect(container.textContent).not.toContain("No related conversations yet.");
    expect(
      document.querySelector<HTMLElement>(".spatial-status")?.hidden,
    ).toBe(true);
    expect(
      document.querySelector<HTMLElement>(".spatial-status")?.textContent,
    ).toBe("");
    expect(
      container.querySelectorAll(
        ".spatial-reader-semantic-card:not([hidden])",
      ),
    ).toHaveLength(0);
  });
});
