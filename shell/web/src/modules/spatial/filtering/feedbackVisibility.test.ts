import { describe, expect, test, vi } from "vitest";
import type { FeedbackAssessment, FeedbackSubject } from "../../../contracts/feedback/feedback";
import { FeedbackVisibility } from "./feedbackVisibility";

const subject: FeedbackSubject = { kind: "context_usefulness",
  context: { authorityId: "messages/local", braneId: "conversation", versionId: "focus-1" },
  target: { authorityId: "records/local", braneId: "record", versionId: "record-1" } };
const strong: FeedbackAssessment = { direction: -1, strength: 3, revision: 1, observedTargetVersionId: "record-1" };

describe("confirmed contextual visibility", () => {
  test("requires the exact conversation, authority, kind and observed target version", () => {
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal);
    state.observe(subject, strong);
    expect(state.suppresses(subject)).toBe(true);
    for (const other of [undefined,
      { ...subject, context: { ...subject.context, braneId: "elsewhere" } },
      { ...subject, target: { ...subject.target, authorityId: "foreign" } },
      { ...subject, target: { ...subject.target, versionId: "record-2" } },
      { ...subject, kind: "different" }]) expect(state.suppresses(other)).toBe(false);
    expect(state.suppresses({ ...subject, context: { ...subject.context, versionId: "focus-2" } })).toBe(true);
    state.uncertain(subject);
    expect(state.suppresses(subject)).toBe(false);
    state.observe(subject, { ...strong, observedTargetVersionId: undefined });
    expect(state.suppresses(subject)).toBe(false);
  });

  test("reveals for undo without altering facts, restores neutral, and resets for another conversation", () => {
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal);
    state.observe(subject, strong);
    state.update("conversation", [subject, subject]);
    expect(state.control.textContent).toBe("Hidden by feedback (1)");
    state.control.click();
    expect(state.suppresses(subject)).toBe(false);
    state.update("elsewhere", []);
    state.update("conversation", [subject]);
    expect(state.suppresses(subject)).toBe(true);
    state.observe(subject, { ...strong, direction: 0, strength: 0, revision: 2 });
    state.update("conversation", [subject]);
    expect(state.control.hidden).toBe(true);
    expect(state.suppresses(subject)).toBe(false);
    state.observe(subject, strong); // A slow old inspection cannot undo the withdrawal.
    expect(state.suppresses(subject)).toBe(false);
    state.observe(subject, { ...strong, strength: 2, revision: 3 });
    expect(state.suppresses(subject)).toBe(false);
  });

  test("hidden items still reconcile canonical feedback after focus invalidation", async () => {
    const inspectFeedback = vi.fn(async () => ({ ...strong, direction: 0 as const, strength: 0 as const, revision: 2 }));
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback, setFeedback: vi.fn() }));
    state.observe(subject, strong);
    state.update("conversation", [subject]);
    expect(inspectFeedback).not.toHaveBeenCalled();
    const changed = { ...subject, context: { ...subject.context, versionId: "focus-2" } };
    state.update("conversation", [changed]);
    await vi.waitFor(() => expect(state.suppresses(changed)).toBe(false));
    expect(inspectFeedback).toHaveBeenCalledOnce();
  });

  test("canonical feedback invalidation rereads the same subject to reveal an external undo", async () => {
    const inspectFeedback = vi.fn(async () => ({ ...strong, direction: 0 as const, strength: 0 as const, revision: 2 }));
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback, setFeedback: vi.fn() }));
    state.observe(subject, strong);
    state.update("conversation", [subject]);
    state.invalidate();
    expect(state.allowsAutomaticOffer(subject)).toBe(false);
    await vi.waitFor(() => expect(state.suppresses(subject)).toBe(false));
    expect(inspectFeedback).toHaveBeenCalledWith(subject, expect.any(AbortSignal));
    expect(state.allowsAutomaticOffer(subject)).toBe(true);
  });

  test("returning to a conversation rechecks hidden feedback even with identical source versions", async () => {
    const inspectFeedback = vi.fn(async () => ({ ...strong, direction: 0 as const, strength: 0 as const, revision: 2 }));
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback, setFeedback: vi.fn() }));
    state.observe(subject, strong);
    state.update("conversation", [subject]);
    state.update("elsewhere", []);
    state.update("conversation", [subject]);
    await vi.waitFor(() => expect(state.suppresses(subject)).toBe(false));
    expect(inspectFeedback).toHaveBeenCalledOnce();
  });

  test("fences hidden inspections after uncertainty and a newer acknowledged assessment", async () => {
    let finish!: (value: FeedbackAssessment) => void;
    let fail!: (reason: Error) => void;
    const inspectFeedback = vi.fn(() => new Promise<FeedbackAssessment>((resolve, reject) => {
      finish = resolve; fail = reject;
    }));
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback, setFeedback: vi.fn() }));
    const changed = { ...subject, context: { ...subject.context, versionId: "focus-2" } };
    state.observe(subject, strong);
    state.update("conversation", [changed]);
    state.uncertain(changed);
    finish(strong);
    await Promise.resolve();
    expect(state.suppresses(changed)).toBe(false);

    state.observe(subject, strong);
    state.update("conversation", [changed]);
    state.observe(changed, { ...strong, revision: 2 });
    fail(new Error("obsolete inspection failed"));
    await Promise.resolve(); await Promise.resolve();
    expect(state.suppresses(changed)).toBe(true);
  });

  test("automatic offers wait for canonical feedback and refuse strong negatives or unavailable facts", async () => {
    let finish!: (value: FeedbackAssessment | null) => void;
    const inspectFeedback = vi.fn(() => new Promise<FeedbackAssessment | null>(resolve => { finish = resolve; }));
    const state = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback, setFeedback: vi.fn() }));
    const offer = state.eligibleForAutomaticOffer(subject);
    expect(inspectFeedback).toHaveBeenCalledOnce();
    finish(strong);
    expect(await offer).toBe(false);
    expect(await new FeedbackVisibility(vi.fn(), new AbortController().signal)
      .eligibleForAutomaticOffer(subject)).toBe(false);
    const fresh = new FeedbackVisibility(vi.fn(), new AbortController().signal,
      () => ({ inspectFeedback: async () => null, setFeedback: vi.fn() }));
    expect(await fresh.eligibleForAutomaticOffer(subject)).toBe(true);
  });
});
