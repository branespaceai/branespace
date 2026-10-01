import { afterEach, describe, expect, it, vi } from "vitest";
import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../../contracts/feedback/feedback";
import { feedbackControls } from "./feedbackControls";
import { FeedbackVisibility } from "../filtering/feedbackVisibility";

const subject: FeedbackSubject = { kind: "context_usefulness",
  context: { authorityId: "messages/local", braneId: "conversation", versionId: "revision-1" },
  target: { authorityId: "messages/local", braneId: "message", versionId: "message" } };
afterEach(() => document.body.replaceChildren());

describe("contextual feedback", () => {
  it("acknowledges a vote immediately while independent cards save in parallel", async () => {
    const saves: Array<(value: FeedbackAssessment) => void> = [];
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async () => null),
      setFeedback: vi.fn(() => new Promise<FeedbackAssessment>(resolve => saves.push(resolve))),
    };
    const first = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal });
    const second = feedbackControls({ operations: () => operations,
      subject: () => ({ ...subject, target: { ...subject.target, braneId: "another-message" } }),
      signal: new AbortController().signal });
    const compose = document.createElement("textarea");
    document.body.append(first, second, compose);
    const up = first.querySelector<HTMLButtonElement>('button[aria-label="Useful in this conversation"]')!;
    const down = second.querySelector<HTMLButtonElement>('button[aria-label="Less useful in this conversation"]')!;
    up.click();
    expect(up.getAttribute("aria-pressed")).toBe("true");
    expect(first.getAttribute("aria-busy")).toBe("true");
    expect(first.querySelector('[role="status"]')?.classList.contains("br-sr-only")).toBe(true);
    expect(down.disabled).toBe(false);
    down.click();
    compose.focus();
    compose.value = "Continue chatting";
    await vi.waitFor(() => expect(saves).toHaveLength(2));
    expect(document.activeElement).toBe(compose);
    // Another click on this pending assessment never duplicates its mutation.
    up.click();
    saves[1]!({ direction: -1, strength: 2, revision: 1 });
    saves[0]!({ direction: 1, strength: 2, revision: 1 });
    await vi.waitFor(() => expect(first.getAttribute("aria-busy")).toBe("false"));
    expect(operations.setFeedback).toHaveBeenCalledTimes(2);
    expect(up.getAttribute("aria-pressed")).toBe("true");
    expect(down.getAttribute("aria-pressed")).toBe("true");
    expect(first.querySelector('[role="status"]')?.textContent).toBe("Saved");
    expect(first.querySelector('[role="status"]')?.classList.contains("br-sr-only")).toBe(true);
    expect(document.activeElement).toBe(compose);
    expect(compose.value).toBe("Continue chatting");
  });

  it("shows an unconfirmed save without keeping an optimistic vote or replaying it", async () => {
    let reject!: (error: Error) => void;
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async () => null),
      setFeedback: vi.fn(() => new Promise<FeedbackAssessment>((_resolve, fail) => { reject = fail; })),
    };
    const root = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal });
    document.body.append(root);
    const up = root.querySelector<HTMLButtonElement>("button")!;
    up.click();
    expect(up.getAttribute("aria-pressed")).toBe("true");
    await vi.waitFor(() => expect(operations.setFeedback).toHaveBeenCalledOnce());
    reject(new Error("Response lost"));
    await vi.waitFor(() => expect(root.getAttribute("aria-busy")).toBe("false"));
    expect(up.getAttribute("aria-pressed")).toBe("false");
    expect(root.querySelector('[role="status"]')?.classList.contains("br-sr-only")).toBe(false);
    expect(root.textContent).toContain("Could not confirm");
    root.dispatchEvent(new Event("feedbackrefresh"));
    await Promise.resolve();
    expect(operations.setFeedback).toHaveBeenCalledOnce();
  });

  it("reconciles a new focus version when the ranking arrives before the save response", async () => {
    let active = subject;
    let finish!: (assessment: FeedbackAssessment) => void;
    const saved: FeedbackAssessment = { direction: 1, strength: 2, revision: 1 };
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async () => active === subject ? null : saved),
      setFeedback: vi.fn(() => new Promise<FeedbackAssessment>(resolve => { finish = resolve; })),
    };
    const root = feedbackControls({ operations: () => operations, subject: () => active,
      signal: new AbortController().signal });
    document.body.append(root);
    const up = root.querySelector<HTMLButtonElement>("button")!;
    up.click();
    await vi.waitFor(() => expect(operations.setFeedback).toHaveBeenCalledOnce());
    active = { ...subject, context: { ...subject.context, versionId: "ranked-focus" } };
    root.dispatchEvent(new Event("feedbackrefresh"));
    finish(saved);
    await vi.waitFor(() => expect(up.getAttribute("aria-pressed")).toBe("true"));
    expect(operations.inspectFeedback).toHaveBeenLastCalledWith(active, expect.any(AbortSignal));
    expect(operations.setFeedback).toHaveBeenCalledOnce();
  });

  it("restores saved feedback when a card appears without requiring hover or focus", async () => {
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async (): Promise<FeedbackAssessment> => ({ direction: -1, strength: 3, revision: 2 })),
      setFeedback: vi.fn(),
    };
    const root = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal });
    document.body.append(root);
    await vi.waitFor(() => expect(root.querySelector('button[aria-label="Less useful in this conversation"]')
      ?.getAttribute("aria-pressed")).toBe("true"));
    expect(root.querySelector("select")!.value).toBe("3");
    expect(root.querySelector("select")!.hidden).toBe(false);
    expect(operations.setFeedback).not.toHaveBeenCalled();
  });

  it("loads on focus without swallowing the first vote, replaces strength, and clears", async () => {
    let saved: FeedbackAssessment | null = null;
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async () => saved),
      setFeedback: vi.fn(async command => saved = { direction: command.direction,
        strength: command.strength, revision: command.revision + 1 }),
    };
    const root = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal });
    document.body.append(root);
    const up = root.querySelector<HTMLButtonElement>('button[aria-label="Useful in this conversation"]')!;
    expect(up.querySelector(".br-icon")).not.toBeNull();
    expect(up.textContent).toBe("");
    expect(up.getAttribute("data-ui-tooltip")).toBe("Useful in this conversation");
    expect(up.hasAttribute("title")).toBe(false);
    expect(up.classList.contains("br-icon-button")).toBe(true);
    up.focus();
    up.click();
    await vi.waitFor(() => expect(saved?.direction).toBe(1));
    expect(saved).toEqual({ direction: 1, strength: 2, revision: 1 });
    expect(up.getAttribute("aria-pressed")).toBe("true");
    const strength = root.querySelector("select")!;
    strength.value = "3";
    strength.dispatchEvent(new Event("change"));
    await vi.waitFor(() => expect(saved?.revision).toBe(2));
    expect((saved as FeedbackAssessment | null)?.strength).toBe(3);
    root.querySelector<HTMLButtonElement>('button[aria-label="Clear feedback"]')!.click();
    await vi.waitFor(() => expect(saved?.revision).toBe(3));
    expect(saved).toEqual({ direction: 0, strength: 0, revision: 3 });
  });

  it("does not submit a relabeled vote when the conversation changes during inspection", async () => {
    let resolve!: (value: FeedbackAssessment | null) => void;
    let active: FeedbackSubject = subject;
    const setFeedback = vi.fn();
    const root = feedbackControls({ operations: () => ({ inspectFeedback: () => new Promise(r => resolve = r), setFeedback }),
      subject: () => active, signal: new AbortController().signal });
    document.body.append(root);
    root.querySelector("button")!.click();
    active = { ...subject, context: { ...subject.context, versionId: "revision-2" } };
    resolve(null);
    await vi.waitFor(() => expect(root.textContent).toContain("Could not confirm"));
    expect(setFeedback).not.toHaveBeenCalled();
  });

  it("ignores a secondary control's old inspection after an uncertain clear", async () => {
    const strong: FeedbackAssessment = { direction: -1, strength: 3, revision: 1,
      observedTargetVersionId: subject.target.versionId };
    let finishSecondary!: (value: FeedbackAssessment) => void;
    let rejectClear!: (error: Error) => void;
    const visibility = new FeedbackVisibility(vi.fn(), new AbortController().signal);
    const inspectFeedback = vi.fn<FeedbackOperations["inspectFeedback"]>()
      .mockResolvedValueOnce(strong)
      .mockImplementationOnce(() => new Promise(resolve => { finishSecondary = resolve; }));
    const setFeedback = vi.fn<FeedbackOperations["setFeedback"]>(() => new Promise((_resolve, reject) => { rejectClear = reject; }));
    const operations = { inspectFeedback, setFeedback };
    const primary = feedbackControls({ operations: () => operations, subject: () => subject,
      visibility, signal: new AbortController().signal });
    const secondary = feedbackControls({ operations: () => operations, subject: () => subject,
      visibility, signal: new AbortController().signal });
    document.body.append(primary, secondary);
    await vi.waitFor(() => expect(visibility.suppresses(subject)).toBe(true));
    primary.querySelector<HTMLButtonElement>('[aria-label="Clear feedback"]')!.click();
    await vi.waitFor(() => expect(setFeedback).toHaveBeenCalledOnce());
    rejectClear(new Error("lost write response"));
    await vi.waitFor(() => expect(visibility.suppresses(subject)).toBe(false));
    finishSecondary(strong);
    await vi.waitFor(() => expect(secondary.querySelector('[aria-label="Less useful in this conversation"]')
      ?.getAttribute("aria-pressed")).toBe("true"));
    expect(visibility.suppresses(subject)).toBe(false);
    expect(setFeedback).toHaveBeenCalledOnce();
  });
});
