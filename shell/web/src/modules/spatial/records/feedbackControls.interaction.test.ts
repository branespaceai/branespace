import { afterEach, describe, expect, it, vi } from "vitest";
import type { FeedbackAssessment, FeedbackOperations, FeedbackSubject } from "../../../contracts/feedback/feedback";
import { feedbackControls } from "./feedbackControls";

const subject: FeedbackSubject = { kind: "context_usefulness",
  context: { authorityId: "messages/local", braneId: "conversation", versionId: "revision-1" },
  target: { authorityId: "messages/local", braneId: "message", versionId: "message" } };
afterEach(() => document.body.replaceChildren());

describe("contextual feedback", () => {
  it("restores saved feedback when a card appears without requiring hover or focus", async () => {
    const operations: FeedbackOperations = {
      inspectFeedback: vi.fn(async (): Promise<FeedbackAssessment> => ({ direction: -1, strength: 3, revision: 2 })),
      setFeedback: vi.fn(),
    };
    const root = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal, changed: vi.fn() });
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
    const changed = vi.fn();
    const root = feedbackControls({ operations: () => operations, subject: () => subject,
      signal: new AbortController().signal, changed });
    document.body.append(root);
    const up = root.querySelector<HTMLButtonElement>('button[aria-label="Useful in this conversation"]')!;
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
    expect(changed).toHaveBeenCalledTimes(3);
  });

  it("does not submit a relabeled vote when the conversation changes during inspection", async () => {
    let resolve!: (value: FeedbackAssessment | null) => void;
    let active: FeedbackSubject = subject;
    const setFeedback = vi.fn();
    const root = feedbackControls({ operations: () => ({ inspectFeedback: () => new Promise(r => resolve = r), setFeedback }),
      subject: () => active, signal: new AbortController().signal, changed: vi.fn() });
    document.body.append(root);
    root.querySelector("button")!.click();
    active = { ...subject, context: { ...subject.context, versionId: "revision-2" } };
    resolve(null);
    await vi.waitFor(() => expect(root.textContent).toContain("Could not confirm"));
    expect(setFeedback).not.toHaveBeenCalled();
  });
});
