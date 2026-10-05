import { vi } from "vitest";
import type {
  FunctionToolConversationOperations,
  FunctionToolConsentReview,
} from "../src/contracts/functionTools/functionToolRuns";
import { ACTIVE_GRANT_REVIEW, GRANT_PROFILE } from "./functionToolGrants";

export const CONVERSATION_TOOL_PROFILE = {
  ...GRANT_PROFILE,
  availability: "indeterminate" as const,
  availabilityReason: "function_tool_run_review_required",
};

export function toolReview(
  reviewId = "initial-review",
): FunctionToolConsentReview {
  return {
    reviewId,
    fingerprint: `sha256:${"7".repeat(64)}`,
    rendering:
      'Exact Core request\n<script>must stay literal</script>\n{"query":"visible arguments"}',
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
  };
}

export function functionToolOperations() {
  return {
    refreshFunctionToolCatalogs: vi.fn<FunctionToolConversationOperations["refreshFunctionToolCatalogs"]>().mockResolvedValue(undefined),
    getTurnReceipts: vi.fn<
      FunctionToolConversationOperations["getTurnReceipts"]
    >(({ signal }) => untilAborted(signal)),
    listFunctionToolProfiles: vi.fn<
      FunctionToolConversationOperations["listFunctionToolProfiles"]
    >(async () => ({
      presets: [CONVERSATION_TOOL_PROFILE],
      limit: 50,
      returnedCount: 1,
      nextAfterPresetId: null,
    })),
    inspectFunctionToolGrants: vi.fn<
      FunctionToolConversationOperations["inspectFunctionToolGrants"]
    >(async () => ACTIVE_GRANT_REVIEW),
    submit: vi.fn<FunctionToolConversationOperations["submit"]>(),
    recoverSubmission: vi.fn<FunctionToolConversationOperations["recoverSubmission"]>().mockResolvedValue(null),
    recoverQueuedTurn: vi.fn<NonNullable<FunctionToolConversationOperations["recoverQueuedTurn"]>>().mockResolvedValue("attached"),
    observeInitial: vi.fn<FunctionToolConversationOperations["observeInitial"]>(
      ({ signal }) => untilAborted(signal),
    ),
    observeOperation: vi.fn<
      FunctionToolConversationOperations["observeOperation"]
    >(({ signal }) => untilAborted(signal)),
    decideInitial: vi.fn<FunctionToolConversationOperations["decideInitial"]>(
      async () => "initialized",
    ),
    decideOperation: vi.fn<
      FunctionToolConversationOperations["decideOperation"]
    >(async () => "approved"),
    forgetTurn: vi.fn<FunctionToolConversationOperations["forgetTurn"]>(),
    retireToolPresenter: vi.fn<
      FunctionToolConversationOperations["retireToolPresenter"]
    >(async () => "retired"),
    clear: vi.fn<FunctionToolConversationOperations["clear"]>(),
  };
}

export function untilAborted(signal: AbortSignal | undefined): Promise<never> {
  return new Promise((_resolve, reject) => {
    const abort = () => reject(new DOMException("Stopped", "AbortError"));
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
  });
}
