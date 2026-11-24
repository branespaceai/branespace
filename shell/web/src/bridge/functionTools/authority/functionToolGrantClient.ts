import {
  FunctionToolGrantMutationError,
  FunctionToolCatalogReadinessError,
  FunctionToolProfileToolsChangedError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantReview,
} from "../../../contracts/functionTools/functionToolGrants";
import { ApiClientError } from "../../transport/apiClient";
import { functionToolGrantReviewMatchesProfile } from "../../../presenter/functionToolGrantReview";
import { requireExactRecord } from "../../agents/agenticProjectionValidation";
import { isProfileCatalogExpiredHttp, isProfileToolsChangedHttp, PROFILE_GRANT_REVIEW_HTTP, PROFILE_TOOLS_CHANGED_HTTP } from "../profiles/functionToolProfileErrors";
import { createRememberedToolConsentOperations } from "./rememberedToolConsentClient";
import { createFunctionToolCatalogReadiness } from "../profiles/functionToolCatalogReadiness";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import {
  functionToolInteger as integer,
  functionToolOpaqueId as opaque,
  functionToolProfileId as profileId,
  functionToolRevision as revision,
  functionToolString as string,
  invalidFunctionToolResponse as invalid,
} from "../profiles/functionToolResponses";
import {
  parseFunctionToolGrantMutation,
  parseFunctionToolGrantReview,
} from "./functionToolGrantResponses";

const ROOT = "/api/v1/agent-run-sequential-function-tool-composition-presets";
const MAX_RESPONSE_BYTES = 2_097_152;
type Options<K extends keyof FunctionToolGrantOperations> = Parameters<
  NonNullable<FunctionToolGrantOperations[K]>
>[0];

function grantQuery(options: Options<"inspectFunctionToolGrants">) {
  const presetId = profileId(options.presetId);
  const expected = revision(options.expectedRevision);
  const allowance = integer(options.computerAllowance, 1, Number.MAX_SAFE_INTEGER);
  const lifetime = integer(options.delegationLifetimeSeconds, 1, Number.MAX_SAFE_INTEGER);
  const query = new URLSearchParams({
    expected_revision: expected, computer_allowance: String(allowance),
    delegation_lifetime_seconds: String(lifetime),
  });
  return { presetId, expected, allowance, lifetime, query };
}

function throwGrantReadError(error: unknown): never {
  if (isProfileCatalogExpiredHttp(error)) throw new FunctionToolCatalogReadinessError("expired");
  if (isProfileToolsChangedHttp(error)) throw new FunctionToolProfileToolsChangedError();
  throw error;
}

export function createFunctionToolGrantOperations(
  client: TrustedRouteClient,
  currentPresenterId: () => string,
): FunctionToolGrantOperations {
  const headers = () => ({
    "Branespace-Presenter-Session-Id": opaque(currentPresenterId()),
  });
  // One Shell shares this reader between Settings and its conversation views.
  // Only pending, identical reads coalesce. Never reuse a completed review for a command.
  const reads = new Map<string, {
    promise: Promise<FunctionToolGrantReview>;
    started: number;
    subscribers: number;
    version?: number;
    profileKey: string;
    stale: boolean;
  }>();
  let readTail = Promise.resolve();
  const catalogs = createFunctionToolCatalogReadiness(client, currentPresenterId);
  // Older nodes only expose explicit reviews. Keep their scoped counts for display
  // in this Shell session, without retaining grant requirements or replaying a review.
  const lastReviews = new Map<string, {
    presenter: string; scope: string; revision: string; snapshot: string; pending: number;
  }>();
  let mutationVersion = 0;
  let mutationsInFlight = 0;

  function waitForRead<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
    if (!signal) return promise;
    return new Promise((resolve, reject) => {
      const abort = () => reject(new DOMException("Permission review cancelled.", "AbortError"));
      if (signal.aborted) return abort();
      signal.addEventListener("abort", abort, { once: true });
      promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
    });
  }

  async function command(
    options:
      | Options<"authorizeFunctionToolGrants">
      | Options<"revokeFunctionToolGrant">,
    operation: "authorize_all" | "revoke",
    selectors: () => {
      readonly suffix: string;
      readonly body: Record<string, unknown>;
    },
  ) {
    let request;
    try {
      const presetId = profileId(options.presetId);
      const expected = revision(options.expectedPresetRevision);
      const selection = selectors();
      request = {
        presetId,
        expected,
        path: `${ROOT}/${presetId}/grant-requirements/${selection.suffix}`,
        headers: headers(),
        body: {
          ...selection.body,
          expected_preset_revision: expected,
          idempotency_key: string(options.idempotencyKey, 200),
        },
      };
    } catch {
      throw new FunctionToolGrantMutationError("refused");
    }
    const last = lastReviews.get(request.presetId);
    const reviewed = operation === "authorize_all" && last && "snapshotId" in options &&
      last.snapshot === options.snapshotId && last.revision === request.expected &&
      last.presenter === request.headers["Branespace-Presenter-Session-Id"] ? last : undefined;
    const version = ++mutationVersion;
    mutationsInFlight++;
    // An exact grant can be shared by multiple profiles, even if the reply is lost.
    lastReviews.clear();
    try {
      const result = parseFunctionToolGrantMutation(
        await client.post(request.path, {
          body: request.body,
          headers: request.headers,
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
          ...(operation === "authorize_all" ? { errorDetails: PROFILE_TOOLS_CHANGED_HTTP } : {}),
        }),
      );
      if (
        result.presetId !== request.presetId ||
        result.presetRevision !== request.expected ||
        result.operation !== operation
      )
        invalid();
      if (reviewed && !result.duplicate && !options.signal?.aborted && reviewed.presenter === currentPresenterId() &&
          version === mutationVersion && mutationsInFlight === 1) {
        lastReviews.set(result.presetId, { ...reviewed, pending: 0 });
      }
      return result;
    } catch (error) {
      if (operation === "authorize_all" && isProfileToolsChangedHttp(error))
        throw new FunctionToolProfileToolsChangedError();
      if (error instanceof ApiClientError && error.kind === "http") {
        if (error.status === 409)
          throw new FunctionToolGrantMutationError("conflict");
        if ([401, 403, 404, 422].includes(error.status ?? 0))
          throw new FunctionToolGrantMutationError("refused");
      }
      throw new FunctionToolGrantMutationError("outcome_unknown");
    } finally {
      mutationsInFlight--;
    }
  }
  return Object.freeze({
    ...createRememberedToolConsentOperations(client, currentPresenterId),
    async inspectFunctionToolAccessStatus(options: Options<"inspectFunctionToolAccessStatus">) {
      const { presetId, expected, allowance, lifetime, query } = grantQuery(options);
      const requestHeaders = headers();
      const presenter = requestHeaders["Branespace-Presenter-Session-Id"];
      try {
        const result = requireExactRecord(await client.get(`${ROOT}/${presetId}/access-status?${query}`, {
          headers: requestHeaders, signal: options.signal, maxResponseBytes: 4096,
          errorDetails: { ...PROFILE_GRANT_REVIEW_HTTP, 404: ["Not Found"] },
        }), ["preset_id", "preset_revision", "presenter_session_id", "computer_allowance", "delegation_lifetime_seconds", "pending_permissions"]);
        if (options.signal?.aborted || currentPresenterId() !== presenter || result.presenter_session_id !== presenter ||
            result.preset_id !== presetId || result.preset_revision !== expected ||
            result.computer_allowance !== allowance || result.delegation_lifetime_seconds !== lifetime) invalid();
        const pending = integer(result.pending_permissions, 0, 72);
        lastReviews.delete(presetId);
        return pending;
      } catch (error) {
        if (options.signal?.aborted || currentPresenterId() !== presenter) throw error;
        if (error instanceof ApiClientError && error.kind === "http" && error.status === 404 && error.detailCode === "Not Found") {
          const last = lastReviews.get(presetId);
          return { lastReviewedPending: last?.presenter === presenter && last.scope === query.toString() ? last.pending : null };
        }
        lastReviews.delete(presetId);
        throwGrantReadError(error);
      }
    },
    async refreshFunctionToolCatalogs(options: Options<"refreshFunctionToolCatalogs">) {
      lastReviews.delete(options.presetId);
      await catalogs.refreshFunctionToolCatalogs(options);
      // A new review cannot coalesce with a read started before explicit refresh.
      // Its own 60-second read budget remains separate from catalog discovery.
      const profileKey = `${options.presetId}:${options.expectedRevision}`;
      for (const [key, read] of reads) {
        if (read.profileKey === profileKey) {
          read.stale = true;
          reads.delete(key);
        }
      }
    },
    async inspectFunctionToolGrants(
      options: Options<"inspectFunctionToolGrants">,
    ) {
      const { presetId, expected, allowance, lifetime, query } = grantQuery(options);
      const requestHeaders = headers();
      const path = `${ROOT}/${presetId}/grant-requirements?${query}`;
      const key = `${requestHeaders["Branespace-Presenter-Session-Id"]}:${path}`;
      const requestedAt = performance.now();
      if (options.signal?.aborted) throw new DOMException("Permission review cancelled.", "AbortError");
      let read = reads.get(key);
      if (!read) {
        if (reads.size >= 16) throw new Error("Permission review capacity reached.");
        lastReviews.delete(presetId);
        const pending = { promise: undefined! as Promise<FunctionToolGrantReview>, started: requestedAt,
          subscribers: 0, profileKey: `${presetId}:${expected}`, stale: false,
          version: mutationsInFlight ? undefined : mutationVersion };
        pending.promise = readTail.then(async () => {
          if (pending.stale || !pending.subscribers || headers()["Branespace-Presenter-Session-Id"] !== requestHeaders["Branespace-Presenter-Session-Id"])
            throw new DOMException("Permission review cancelled.", "AbortError");
          const request = new AbortController();
          // Metadata preparation may outlive the old 8/15-second UI deadlines.
          // Cancelling a view must not abort a read still used by another view.
          const remaining = 60_000 - (performance.now() - pending.started);
          if (remaining <= 0) throw new DOMException("Permission review timed out.", "TimeoutError");
          const timeout = setTimeout(() => request.abort(), remaining);
          try {
            const result = parseFunctionToolGrantReview(await client.get(path, {
              headers: requestHeaders,
              signal: request.signal,
              maxResponseBytes: MAX_RESPONSE_BYTES,
              errorDetails: PROFILE_GRANT_REVIEW_HTTP,
            }));
            if (request.signal.aborted || pending.stale || result.presetId !== presetId ||
              result.presetRevision !== expected || result.computerAllowance !== allowance ||
              result.delegationLifetimeSeconds !== lifetime || result.presenterSessionId !==
              requestHeaders["Branespace-Presenter-Session-Id"] ||
              currentPresenterId() !== result.presenterSessionId) invalid();
            return result;
          } catch (error) {
            if (!request.signal.aborted && !pending.stale &&
                currentPresenterId() === requestHeaders["Branespace-Presenter-Session-Id"]) throwGrantReadError(error);
            throw error;
          } finally {
            clearTimeout(timeout);
          }
        }).finally(() => { if (reads.get(key) === pending) reads.delete(key); });
        readTail = pending.promise.then(() => undefined, () => undefined);
        reads.set(key, pending);
        read = pending;
      }
      read.subscribers += 1;
      try {
        const result = await waitForRead(read.promise, options.signal);
        if (options.profile && !options.signal?.aborted && !read.stale && read.version === mutationVersion &&
            currentPresenterId() === result.presenterSessionId && functionToolGrantReviewMatchesProfile(result, options.profile, allowance, lifetime)) {
          lastReviews.set(presetId, { presenter: result.presenterSessionId, scope: query.toString(), revision: expected,
            snapshot: result.grantRequirementsSnapshotId,
            pending: result.requirements.filter(item => item.grantStatus !== "active").length });
          if (lastReviews.size > 16) lastReviews.delete(lastReviews.keys().next().value!);
        }
        // A later subscriber cannot extend the original read's conservative TTL.
        return { ...result, expiresInSeconds: Math.max(0, Math.min(result.expiresInSeconds,
          Math.floor(result.expiresInSeconds - (requestedAt - read.started) / 1000))) };
      } finally {
        read.subscribers -= 1;
      }
    },
    authorizeFunctionToolGrants(
      options: Options<"authorizeFunctionToolGrants">,
    ) {
      return command(options, "authorize_all", () => ({
        suffix: "authorize-all",
        body: { grant_requirements_snapshot_id: opaque(options.snapshotId) },
      }));
    },
    revokeFunctionToolGrant(options: Options<"revokeFunctionToolGrant">) {
      return command(options, "revoke", () => ({
        suffix: `${opaque(options.requirementId)}/revoke`,
        body: {
          expected_grant_revision: integer(
            options.expectedGrantRevision,
            1,
            Number.MAX_SAFE_INTEGER,
          ),
        },
      }));
    },
  });
}
