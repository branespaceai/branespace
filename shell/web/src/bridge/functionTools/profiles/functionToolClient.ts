import {
  FunctionToolProfileMutationError,
  FunctionToolOptionsReadError,
  TEXT_FUNCTION_TOOLS,
  CONTEXTUAL_FUNCTION_TOOLS,
  INSTRUCTION_CONTEXT_FUNCTION_TOOLS,
  UNIFIED_FUNCTION_TOOLS,
  type FunctionToolProfileOperations,
  type FunctionToolProfileWrite,
} from "../../../contracts/functionTools/functionTools";
import { ApiClientError } from "../../transport/apiClient";
import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import {
  functionToolArray,
  functionToolInteger,
  functionToolOneOf,
  functionToolOpaqueId,
  functionToolProfileId,
  functionToolProfileKind,
  functionToolRevision,
  functionToolString,
  invalidFunctionToolResponse,
  parseFunctionToolCompositionOptions,
  parseFunctionToolLeafDependents,
  parseFunctionToolMutation,
  parseFunctionToolOptions,
  parseFunctionToolPage,
  parseFunctionToolProfile,
  uniqueFunctionToolIds,
} from "./functionToolResponses";

const ROOT = "/api/v1/agent-run-sequential-function-tool-composition-presets";
const MAX_RESPONSE_BYTES = 2_097_152;
type Request = { readonly signal?: AbortSignal };
type Options<K extends keyof FunctionToolProfileOperations> = Parameters<
  FunctionToolProfileOperations[K]
>[0];

export function createFunctionToolProfileOperations(
  client: TrustedRouteClient,
): FunctionToolProfileOperations {
  function get<T>(
    path: string,
    options: Request,
    parse: (value: unknown) => T,
    errorDetails?: Readonly<Record<number, readonly string[]>>,
  ): Promise<T> {
    return client
      .get(path, {
        signal: options.signal,
        maxResponseBytes: MAX_RESPONSE_BYTES,
        ...(errorDetails ? { errorDetails } : {}),
      })
      .then(parse);
  }
  async function command<T>(
    method: "post" | "put" | "delete",
    options: Request,
    prepare: () => { path: string; body: Record<string, unknown> },
    parse: (value: unknown) => T,
  ): Promise<T> {
    let request: ReturnType<typeof prepare>;
    try {
      request = prepare();
    } catch {
      throw new FunctionToolProfileMutationError("refused");
    }
    try {
      return parse(
        await client[method](request.path, {
          body: request.body,
          signal: options.signal,
          maxResponseBytes: MAX_RESPONSE_BYTES,
        }),
      );
    } catch (error) {
      if (error instanceof ApiClientError && error.kind === "http") {
        if (error.status === 409)
          throw new FunctionToolProfileMutationError("conflict");
        if ([401, 403, 404, 422].includes(error.status ?? 0))
          throw new FunctionToolProfileMutationError("refused");
      }
      throw new FunctionToolProfileMutationError("outcome_unknown");
    }
  }
  function save(
    options: FunctionToolProfileWrite,
    current?: { presetId: string; expectedRevision: string },
  ) {
    let body: Record<string, unknown>;
    return command(
      current ? "put" : "post",
      options,
      () => {
        body = writeBody(options);
        return {
          path: current
            ? `${ROOT}/${functionToolProfileId(current.presetId)}`
            : ROOT,
          body: current
            ? {
                ...body,
                expected_revision: functionToolRevision(
                  current.expectedRevision,
                ),
              }
            : body,
        };
      },
      (value) => {
        const result = parseFunctionToolMutation(value);
        const raw = value as { preset: Record<string, unknown> };
        for (const [key, requested] of Object.entries(body)) {
          if (
            [
              "computer_resource_reference",
              "tool_options_snapshot_id",
              "tool_binding_ids",
            ].includes(key)
          )
            continue;
          if (raw.preset[key] !== requested)
            return invalidFunctionToolResponse();
        }
        if (
          result.preset.status !== "active" ||
          (current && result.preset.presetId !== current.presetId) ||
          result.preset.functionToolBindings
            .map((item) => item.bindingId)
            .join(",") !== options.bindingIds.join(",")
        )
          return invalidFunctionToolResponse();
        return result;
      },
    );
  }
  return Object.freeze({
    listFunctionToolLeafDependents(
      options: Options<"listFunctionToolLeafDependents">,
    ) {
      const presetId = functionToolProfileId(options.presetId);
      const revision = functionToolRevision(options.expectedRevision);
      const bindingId = functionToolOpaqueId(options.toolBindingId);
      const limit = functionToolInteger(options.limit ?? 50, 1, 100);
      const after =
        options.afterPresetId === undefined
          ? undefined
          : functionToolProfileId(options.afterPresetId);
      const query = new URLSearchParams({
        expected_revision: revision,
        tool_binding_id: bindingId,
        limit: String(limit),
      });
      if (after) query.set("after_preset_id", after);
      return get(
        `${ROOT}/${presetId}/tool-leaf-dependents?${query}`,
        options,
        (value) => {
          const result = parseFunctionToolLeafDependents(value);
          if (
            result.presetId !== presetId ||
            result.presetRevision !== revision ||
            result.toolBindingId !== bindingId ||
            result.limit !== limit ||
            (after !== undefined &&
              (result.profiles.some((item) => item.presetId <= after) ||
                (result.nextAfterPresetId !== null &&
                  result.nextAfterPresetId <= after)))
          )
            return invalidFunctionToolResponse();
          return result;
        },
      );
    },
    listFunctionToolProfiles(
      options: Options<"listFunctionToolProfiles"> = {},
    ) {
      const limit = functionToolInteger(options.limit ?? 50, 1, 100);
      const after =
        options.afterPresetId === undefined
          ? undefined
          : functionToolProfileId(options.afterPresetId);
      const query = new URLSearchParams({ limit: String(limit) });
      if (after !== undefined) query.set("after_preset_id", after);
      return get(`${ROOT}?${query}`, options, (value) => {
        const result = parseFunctionToolPage(value);
        if (
          result.limit !== limit ||
          (after && result.presets.some((item) => item.presetId <= after))
        )
          return invalidFunctionToolResponse();
        return result;
      });
    },
    inspectFunctionToolProfile(options: Options<"inspectFunctionToolProfile">) {
      return get(
        `${ROOT}/${functionToolProfileId(options.presetId)}`,
        options,
        (value) => {
          const result = parseFunctionToolProfile(value);
          if (result.presetId !== options.presetId)
            return invalidFunctionToolResponse();
          return result;
        },
      );
    },
    createFunctionToolProfile(options: FunctionToolProfileWrite) {
      return save(options);
    },
    replaceFunctionToolProfile(options: Options<"replaceFunctionToolProfile">) {
      return save(options, options);
    },
    deleteFunctionToolProfile(options: Options<"deleteFunctionToolProfile">) {
      return command(
        "delete",
        options,
        () => ({
          path: `${ROOT}/${functionToolProfileId(options.presetId)}`,
          body: {
            expected_revision: functionToolRevision(options.expectedRevision),
          },
        }),
        (value) => {
          const result = parseFunctionToolMutation(value);
          if (
            result.preset.presetId !== options.presetId ||
            result.preset.status !== "deleted"
          )
            return invalidFunctionToolResponse();
          return result;
        },
      );
    },
    listFunctionToolCompositionOptions(
      options: Options<"listFunctionToolCompositionOptions">,
    ) {
      const query = new URLSearchParams({
        execution_profile: functionToolProfileKind(options.executionProfile),
      });
      return get(
        `/api/v1/agent-run-sequential-function-tool-composition-options?${query}`,
        options,
        (value) => {
          const result = parseFunctionToolCompositionOptions(value);
          if (result.executionProfile !== options.executionProfile)
            return invalidFunctionToolResponse();
          return result;
        },
      );
    },
    listFunctionToolOptions(options: Options<"listFunctionToolOptions">) {
      const query = new URLSearchParams({
        execution_profile: functionToolProfileKind(options.executionProfile),
        model_provider_id: functionToolString(options.modelProviderId),
        model_id: functionToolString(options.modelId),
      });
      if (options.previewOnly) query.set("purpose", "preview");
      if (
        (options.presetId === undefined) !==
        (options.presetRevision === undefined)
      )
        return Promise.reject(
          new TypeError("Profile selection must be paired."),
        );
      if (options.presetId !== undefined) {
        query.set("preset_id", functionToolProfileId(options.presetId));
        query.set(
          "preset_revision",
          functionToolRevision(options.presetRevision),
        );
      }
      const ids = functionToolArray(
        options.remoteCatalogOperationIds ?? [],
        16,
      ).map(functionToolOpaqueId);
      uniqueFunctionToolIds(ids);
      for (const id of ids) query.append("remote_catalog_operation_ids", id);
      return get(
        `/api/v1/agent-run-sequential-function-tool-options?${query}`,
        options,
        (value) => {
          const result = parseFunctionToolOptions(value);
          if (
            result.modelProviderId !== options.modelProviderId ||
            result.modelId !== options.modelId ||
            result.presetId !== (options.presetId ?? null) ||
            result.presetRevision !== (options.presetRevision ?? null) ||
            result.options.some(
              (item) =>
                item.catalogOperationId !== null &&
                !ids.includes(item.catalogOperationId),
            ) ||
            result.modelContractId !==
              (options.executionProfile === TEXT_FUNCTION_TOOLS
                ? "model.infer.tools.v1"
                : options.executionProfile === CONTEXTUAL_FUNCTION_TOOLS
                  ? "model.infer.contextual_tools.v1"
                  : options.executionProfile === UNIFIED_FUNCTION_TOOLS
                    ? "model.infer.contextual_tools.v4"
                  : options.executionProfile === INSTRUCTION_CONTEXT_FUNCTION_TOOLS
                    ? "model.infer.contextual_tools.v3"
                    : "model.infer.contextual_tools.v2")
          )
            return invalidFunctionToolResponse();
          return result;
        },
        { 409: ["connection_tools_review_required"] },
      ).catch((error: unknown) => {
        if (error instanceof ApiClientError && error.kind === "http" && error.status === 409 &&
            error.detailCode === "connection_tools_review_required")
          throw new FunctionToolOptionsReadError("connections_changed");
        throw error;
      });
    },
  });
}

const NULLABLE_FIELDS = {
  memory_plugin_id: "memoryPluginId",
  memory_recall_provider_id: "memoryRecallProviderId",
  memory_observe_provider_id: "memoryObserveProviderId",
  memory_scope_id: "memoryScopeId",
  image_generation_provider_id: "imageGenerationProviderId",
  image_generation_provider_plugin_id: "imageGenerationProviderPluginId",
  image_generation_model_id: "imageGenerationModelId",
  web_search_provider_id: "webSearchProviderId",
  web_search_provider_plugin_id: "webSearchProviderPluginId",
  web_search_model_id: "webSearchModelId",
} as const;
function writeBody(options: FunctionToolProfileWrite): Record<string, unknown> {
  const body: Record<string, unknown> = {
    display_name: functionToolString(options.displayName, 128),
    execution_profile: functionToolProfileKind(options.executionProfile),
    agent_provider_id: functionToolString(options.agentProviderId),
    agent_provider_plugin_id: functionToolString(options.agentProviderPluginId),
    model_provider_id: functionToolString(options.modelProviderId),
    model_provider_plugin_id: functionToolString(options.modelProviderPluginId),
    model_id: functionToolString(options.modelId),
    compaction_provider_id: options.compactionProviderId == null ? null : functionToolString(options.compactionProviderId),
    compaction_provider_plugin_id: options.compactionProviderPluginId == null ? null : functionToolString(options.compactionProviderPluginId),
    computer_resource_reference: functionToolOpaqueId(
      options.computerResourceReference,
    ),
    memory_mode: functionToolOneOf(options.memoryMode, ["disabled", "bound"]),
    tool_options_snapshot_id: functionToolOpaqueId(options.snapshotId),
    tool_binding_ids: functionToolArray(options.bindingIds, 32).map(
      functionToolOpaqueId,
    ),
  };
  uniqueFunctionToolIds(body.tool_binding_ids as string[]);
  for (const [key, field] of Object.entries(NULLABLE_FIELDS))
    body[key] =
      options[field] === null ? null : functionToolString(options[field]);
  if (
    Object.keys(NULLABLE_FIELDS)
      .filter((key) => key.startsWith("memory_"))
      .some(
        (key) => (body[key] === null) !== (options.memoryMode === "disabled"),
      )
  )
    return invalidFunctionToolResponse();
  for (const prefix of ["image_generation", "web_search"]) {
    if (
      ["provider_id", "provider_plugin_id", "model_id"].some(
        (suffix) =>
          (body[`${prefix}_${suffix}`] === null) !==
          (body[`${prefix}_provider_id`] === null),
      )
    )
      return invalidFunctionToolResponse();
  }
  return body;
}
