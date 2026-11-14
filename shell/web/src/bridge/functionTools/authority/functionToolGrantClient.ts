import {
  FunctionToolGrantMutationError,
  FunctionToolCatalogReadinessError,
  FunctionToolProfileToolsChangedError,
  type FunctionToolGrantOperations,
  type FunctionToolGrantReview,
} from "../../../contracts/functionTools/functionToolGrants";
import { ApiClientError } from "../../transport/apiClient";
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
  FunctionToolGrantOperations[K]
>[0];

export function createFunctionToolGrantOperations(
  client: TrustedRouteClient,
  currentPresenterId: () => string,
): FunctionToolGrantOperations {
  const headers = () => ({
    "Branespace-Presenter-Session-Id": opaque(currentPresenterId()),
  });
  // One Shell shares this reader between Settings and its conversation views.
  // Only pending, identical reads coalesce; completed reviews are never cached.
  const reads = new Map<string, {
    promise: Promise<FunctionToolGrantReview>;
    started: number;
    subscribers: number;
    profileKey: string;
    stale: boolean;
  }>();
  let readTail = Promise.resolve();
  const catalogs = createFunctionToolCatalogReadiness(client, currentPresenterId);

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
    }
  }
  return Object.freeze({
    ...createRememberedToolConsentOperations(client, currentPresenterId),
    async refreshFunctionToolCatalogs(options: Options<"refreshFunctionToolCatalogs">) {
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
      const presetId = profileId(options.presetId);
      const expected = revision(options.expectedRevision);
      const allowance = integer(options.computerAllowance, 1, Number.MAX_SAFE_INTEGER);
      const lifetime = integer(options.delegationLifetimeSeconds, 1, Number.MAX_SAFE_INTEGER);
      const requestHeaders = headers();
      const query = new URLSearchParams({
        expected_revision: expected,
        computer_allowance: String(allowance),
        delegation_lifetime_seconds: String(lifetime),
      });
      const path = `${ROOT}/${presetId}/grant-requirements?${query}`;
      const key = `${requestHeaders["Branespace-Presenter-Session-Id"]}:${path}`;
      const requestedAt = performance.now();
      if (options.signal?.aborted) throw new DOMException("Permission review cancelled.", "AbortError");
      let read = reads.get(key);
      if (!read) {
        if (reads.size >= 16) throw new Error("Permission review capacity reached.");
        const pending = { promise: undefined! as Promise<FunctionToolGrantReview>, started: requestedAt,
          subscribers: 0, profileKey: `${presetId}:${expected}`, stale: false };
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
                currentPresenterId() === requestHeaders["Branespace-Presenter-Session-Id"] &&
                isProfileCatalogExpiredHttp(error)) throw new FunctionToolCatalogReadinessError("expired");
            if (!request.signal.aborted && !pending.stale &&
                currentPresenterId() === requestHeaders["Branespace-Presenter-Session-Id"] &&
                isProfileToolsChangedHttp(error)) throw new FunctionToolProfileToolsChangedError();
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
