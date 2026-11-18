import { afterEach, describe, expect, test, vi } from "vitest";
import { RelatedReadStatus } from "./relatedReadStatus";

const cleanups: Array<() => void> = [];

afterEach(() => {
  cleanups.splice(0).reverse().forEach(cleanup => cleanup());
  vi.useRealTimers();
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

function fixture() {
  vi.useFakeTimers();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  const changed = vi.fn();
  const composer = document.createElement("textarea");
  composer.setAttribute("aria-label", "Message");
  const status = new RelatedReadStatus(changed, () => composer);
  document.body.append(status.fallback, composer);
  cleanups.push(() => status.dispose());
  return { status, changed, composer };
}

async function openDetails(status: RelatedReadStatus): Promise<HTMLElement> {
  status.button.focus();
  status.button.click();
  await vi.advanceTimersByTimeAsync(0);
  const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
  expect(dialog).not.toBeNull();
  return dialog!;
}

function row(dialog: HTMLElement, name: string): HTMLElement {
  const match = [...dialog.querySelectorAll<HTMLElement>("section")]
    .find(section => section.querySelector("strong")?.textContent === name);
  expect(match).toBeDefined();
  return match!;
}

function retry(dialog: HTMLElement, name: string): HTMLButtonElement {
  return row(dialog, name).querySelector<HTMLButtonElement>("button")!;
}

describe("optional related-read status", () => {
  test("keeps one index review action, closes before handoff, and never starts recovery on presentation", async () => {
    const { status } = fixture();
    const anchor = document.createElement("div"); document.body.append(anchor); status.place(anchor);
    const review = document.createElement("button"), narrow = document.createElement("button");
    review.textContent = "Review affected indexes";
    narrow.className = "spatial-indexing-setup";
    narrow.textContent = "Review indexing";
    const action = vi.fn(() => expect(status.button.getAttribute("aria-expanded")).toBe("false"));
    review.addEventListener("click", action);
    status.update("indexes", { message: "One index needs rebuilding.", refreshing: false, actions: [review] });
    status.update("indexing", { message: "Some related items may be missing.", refreshing: false, actions: [narrow] });
    const dialog = await openDetails(status);
    expect(dialog.textContent).toContain("Review affected indexes");
    expect(dialog.textContent).not.toContain("Review indexing");
    expect(action).not.toHaveBeenCalled();
    review.click();
    expect(action).toHaveBeenCalledOnce();
    status.update("indexes", undefined);
    expect((await openDetails(status)).textContent).toContain("Review indexing");
  });

  test("indexing alone never creates a composer fallback and returns focus when its semantic anchor closes", async () => {
    const { status, composer } = fixture();
    status.update("indexes", { message: "An index needs rebuilding.", refreshing: false });
    status.update("indexing", { message: "An earlier index attempt is unconfirmed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(status.button.hidden).toBe(true);
    expect(status.visibleInFallback).toBe(false);
    expect(status.fallback.hidden).toBe(true);
    const anchor = document.createElement("div"); document.body.append(anchor);
    status.place(anchor);
    expect(status.button.hidden).toBe(false);
    status.button.focus();
    status.place();
    expect(status.button.hidden).toBe(true);
    expect(status.visibleInFallback).toBe(false);
    expect(document.activeElement).toBe(composer);
  });

  test("retrieval justifies fallback independently while an open dialog retains indexing detail", async () => {
    const { status, composer } = fixture();
    status.update("indexes", { message: "An index needs rebuilding.", refreshing: false });
    status.update("records", { message: "Records could not be checked.", refreshing: false });
    await vi.advanceTimersByTimeAsync(5_000);
    expect(status.visibleInFallback).toBe(true);
    const dialog = await openDetails(status);
    expect(dialog.textContent).toContain("An index needs rebuilding");
    status.update("records", undefined);
    expect(status.visibleInFallback).toBe(false);
    expect(status.button.hidden).toBe(true);
    expect(document.querySelector('[role="dialog"]')).toBe(dialog);
    expect(row(dialog, "Indexes").hidden).toBe(false);
    dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(document.activeElement).toBe(composer);
  });

  test("shows a settled failure only after its grace and never requests a read on its own", async () => {
    const { status } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Records could not be checked.", refreshing: false, retry: read });
    expect(status.button.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(4_999);
    expect(status.button.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(status.visibleInFallback).toBe(true);
    expect(status.button.getAttribute("aria-label")).toBe("Related records unavailable");
    expect(status.button.getAttribute("aria-haspopup")).toBe("dialog");
    expect(document.querySelector('[role="alert"], [aria-live="assertive"]')).toBeNull();
    await vi.advanceTimersByTimeAsync(20_000);
    expect(read).not.toHaveBeenCalled();
  });

  test("recovery during grace cancels the old presentation without retrying", async () => {
    const { status } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Old failure.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(4_000);
    status.update("records", undefined);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(status.button.hidden).toBe(true);
    expect(status.fallback.hidden).toBe(true);
    expect(read).not.toHaveBeenCalled();
  });

  test("a pending read cannot become a new failure just because time passes", async () => {
    const { status } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Retained failure.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(4_000);
    status.update("records", { message: "Retained failure.", refreshing: true, retry: read });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(status.button.hidden).toBe(true);
    status.update("records", { message: "New settled failure.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(4_999);
    expect(status.button.hidden).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(status.button.hidden).toBe(false);
    expect(read).not.toHaveBeenCalled();
  });

  test("tracks each lane independently and repeated observations do not postpone visibility", async () => {
    const { status } = fixture();
    status.update("conversations", { message: "Conversation check failed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(3_000);
    status.update("records", { message: "Record check failed.", refreshing: false });
    status.update("conversations", { message: "Current conversation failure.", refreshing: false });
    await vi.advanceTimersByTimeAsync(2_000);
    expect(status.button.getAttribute("aria-label")).toBe("Related conversations unavailable");
    await vi.advanceTimersByTimeAsync(3_000);
    expect(status.button.getAttribute("aria-label")).toBe("Related items incomplete");
    const dialog = await openDetails(status);
    expect(row(dialog, "Related conversations").textContent).toContain("Current conversation failure.");
    expect(row(dialog, "Related records").hidden).toBe(false);
    status.update("conversations", undefined);
    expect(row(dialog, "Related conversations").hidden).toBe(true);
    expect(row(dialog, "Related records").hidden).toBe(false);
    expect(status.button.getAttribute("aria-label")).toBe("Related records unavailable");
  });

  test("explicit refresh targets one lane and respects the owner's synchronous pending update", async () => {
    const { status } = fixture();
    const conversations = vi.fn(), records = vi.fn();
    records.mockImplementation(() => status.update("records", {
      message: "Record check failed.", refreshing: true, retry: records,
    }));
    status.update("conversations", { message: "Conversation check failed.", refreshing: false, retry: conversations });
    status.update("records", { message: "Record check failed.", refreshing: false, retry: records });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    const recordsButton = retry(dialog, "Related records");
    recordsButton.click();
    recordsButton.click();
    // A synthetic second event also exercises the callback's state guard.
    recordsButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(records).toHaveBeenCalledOnce();
    expect(conversations).not.toHaveBeenCalled();
    expect(recordsButton.disabled).toBe(true);
    expect(recordsButton.textContent).toBe("Checking…");
    expect(retry(dialog, "Related conversations").disabled).toBe(false);
    status.update("records", { message: "Record check failed again.", refreshing: false, retry: records });
    expect(retry(dialog, "Related records")).toBe(recordsButton);
    expect(recordsButton.disabled).toBe(false);
    recordsButton.click();
    expect(records).toHaveBeenCalledTimes(2);
  });

  test("a no-op refresh callback cannot invent a pending check", async () => {
    const { status } = fixture();
    const records = vi.fn();
    status.update("records", { message: "Record check failed.", refreshing: false, retry: records });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    const action = retry(dialog, "Related records");
    action.click();
    expect(records).toHaveBeenCalledOnce();
    expect(action.disabled).toBe(false);
    expect(action.textContent).toBe("Refresh related records");
    expect(row(dialog, "Related records").textContent).toContain("Record check failed.");
  });

  test("does not invent a retry for a presentation failure without an owner action", async () => {
    const { status } = fixture();
    status.update("view", { message: "The related-item view could not be displayed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    const action = retry(dialog, "Related-item view");
    expect(action.hidden).toBe(true);
    expect(action.disabled).toBe(true);
    expect(row(dialog, "Related-item view").textContent).toContain("could not be displayed");
  });

  test("moves one stable trigger between a visible reader anchor and fallback without losing focus", async () => {
    const { status } = fixture();
    const read = vi.fn();
    const anchor = document.createElement("div");
    document.body.append(anchor);
    status.update("records", { message: "Record check failed.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(5_000);
    status.button.focus();
    const focus = status.button.focus.bind(status.button);
    vi.spyOn(status.button, "focus").mockImplementation(options => {
      // jsdom permits focus through hidden ancestors; browsers do not.
      expect(status.button.closest("[hidden]")).toBeNull();
      focus(options);
    });
    status.place(anchor);
    expect(status.button.parentElement).toBe(anchor);
    expect(status.fallback.hidden).toBe(true);
    expect(document.activeElement).toBe(status.button);
    status.place();
    expect(status.visibleInFallback).toBe(true);
    expect(document.activeElement).toBe(status.button);
    expect(read).not.toHaveBeenCalled();
  });

  test("opens the current facts and returns focus on ordinary dismissal", async () => {
    const { status } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Record check failed.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    expect(dialog.id).toBe(status.button.getAttribute("aria-controls"));
    expect(status.button.getAttribute("aria-expanded")).toBe("true");
    expect(dialog.textContent).toContain("do not prevent you from continuing the conversation");
    expect(dialog.textContent).toContain("Record check failed.");
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Close");
    dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(status.button.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(status.button);
    expect(read).not.toHaveBeenCalled();
  });

  test("returns focus to the conversation if the focused trigger recovers before it is opened", async () => {
    const { status, composer } = fixture();
    status.update("records", { message: "Record check failed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(5_000);
    status.button.focus();
    status.update("records", undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(status.button.hidden).toBe(true);
    expect(document.activeElement).toBe(composer);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });

  test("keeps focus on a reachable control when the focused failure row recovers", async () => {
    const { status } = fixture();
    status.update("records", { message: "Record check failed.", refreshing: false, retry: vi.fn() });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    retry(dialog, "Related records").focus();
    status.update("records", undefined);
    await vi.advanceTimersByTimeAsync(0);
    expect(dialog.textContent).toContain("no longer reports this problem");
    expect(row(dialog, "Related records").hidden).toBe(true);
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement?.closest("[hidden]")).toBeNull();
  });

  test("does not restore focus to a hidden trigger after closing recovered details", async () => {
    const { status, composer } = fixture();
    status.update("records", { message: "Record check failed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    status.update("records", undefined);
    dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(composer);
    expect(document.activeElement?.closest("[hidden]")).toBeNull();
  });

  test("deactivation dismisses details without restoring focus or discarding the observed facts", async () => {
    const { status, composer } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Record check failed.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(5_000);
    await openDetails(status);
    status.dismiss();
    composer.focus();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(status.button.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(composer);
    expect(status.button.hidden).toBe(false);
    const reopened = await openDetails(status);
    expect(row(reopened, "Related records").textContent).toContain("Record check failed.");
    expect(read).not.toHaveBeenCalled();
  });

  test.each(["hidden", "inert", "aria-hidden"])("normal dismissal cannot focus an owner made %s", async attribute => {
    const { status, composer } = fixture();
    const owner = document.createElement("div"), nextView = document.createElement("button");
    document.body.append(owner, nextView);
    owner.append(status.fallback, composer);
    status.update("records", { message: "Record check failed.", refreshing: false });
    await vi.advanceTimersByTimeAsync(5_000);
    const dialog = await openDetails(status);
    dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    owner.setAttribute(attribute, attribute === "aria-hidden" ? "true" : "");
    nextView.focus();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(nextView);
  });

  test("disposal retires timers, the open dialog, tooltip and later updates", async () => {
    const { status, changed } = fixture();
    const read = vi.fn();
    status.update("records", { message: "Record check failed.", refreshing: false, retry: read });
    await vi.advanceTimersByTimeAsync(5_000);
    await openDetails(status);
    status.update("conversations", { message: "Waiting for grace.", refreshing: false });
    status.dispose();
    changed.mockClear();
    await vi.advanceTimersByTimeAsync(20_000);
    status.update("records", { message: "Late reply.", refreshing: false, retry: read });
    status.place(document.body);
    expect(status.button.isConnected).toBe(false);
    expect(status.fallback.isConnected).toBe(false);
    expect(document.querySelector('[role="dialog"], [role="tooltip"]')).toBeNull();
    expect(changed).not.toHaveBeenCalled();
    expect(read).not.toHaveBeenCalled();
  });
});
