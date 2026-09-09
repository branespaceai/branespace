import {
  FunctionToolGrantMutationError,
  type FunctionToolGrantOperations,
} from "../contracts/functionToolGrants";
import { ApiClientError } from "./apiClient";
import { createRememberedToolConsentOperations } from "./rememberedToolConsentClient";
import type { TrustedRouteClient } from "./trustedRouteClient";
import {
  functionToolInteger as integer,
  functionToolOpaqueId as opaque,
  functionToolProfileId as profileId,
  functionToolRevision as revision,
  functionToolString as string,
  invalidFunctionToolResponse as invalid,
} from "./functionToolResponses";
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
    async inspectFunctionToolGrants(
      options: Options<"inspectFunctionToolGrants">,
    ) {
      const presetId = profileId(options.presetId);
      const expected = revision(options.expectedRevision);
      const allowance = integer(options.computerAllowance, 1, 16);
      const lifetime = integer(options.delegationLifetimeSeconds, 1, 3600);
      const requestHeaders = headers();
      const query = new URLSearchParams({
        expected_revision: expected,
        computer_allowance: String(allowance),
        delegation_lifetime_seconds: String(lifetime),
      });
      const result = parseFunctionToolGrantReview(
        await client.get(`${ROOT}/${presetId}/grant-requirements?${query}`, {
          headers: requestHeaders,
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
      if (
        result.presetId !== presetId ||
        result.presetRevision !== expected ||
        result.computerAllowance !== allowance ||
        result.delegationLifetimeSeconds !== lifetime ||
        result.presenterSessionId !==
          requestHeaders["Branespace-Presenter-Session-Id"]
      )
        invalid();
      return result;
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
