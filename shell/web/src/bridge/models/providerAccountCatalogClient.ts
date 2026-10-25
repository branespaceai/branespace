import { parseContextFacts } from "./contextFacts";
import type {
  ModelProviderAccountCatalog,
  ProviderAccountModelClassification,
} from "../../contracts/agents/agentic";
import {
  MAX_IDENTITY_LENGTH,
  requireArray,
  requireExactRecord,
  requireIdentity,
  requireNullableDigest,
  requireNullableIdentity,
  requireNullableString,
  requireString,
} from "../agents/agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

export async function listProviderAccountModels(
  client: TrustedRouteClient,
  providerId: string,
  signal: AbortSignal | undefined,
): Promise<ModelProviderAccountCatalog> {
  const exactProviderId = requireIdentity(providerId, "Model provider identity");
  return parseProviderAccountModels(
    await client.post(
      `/api/v1/model-provider-account-catalog/${encodeURIComponent(exactProviderId)}/query`,
      {
        signal,
        acceptedStatuses: [503],
        maxResponseBytes: 2_097_152,
        body: { max_models: 256 },
      },
    ),
    exactProviderId,
  );
}

function parseProviderAccountModels(
  value: unknown,
  requestedProviderId: string,
): ModelProviderAccountCatalog {
  const record = requireExactRecord(value, [
    "state",
    "reason",
    "requested_provider_id",
    "provider_id",
    "provider_plugin_id",
    "capability_name",
    "provider_class",
    "data_egress_class",
    "connection_type_id",
    "provider_artifact_digest",
    "models",
  ]);
  const state = requireString(record.state, 1, 32, "Account catalog state");
  if (state !== "ready" && state !== "unavailable") {
    throw new TypeError("Account catalog state is invalid.");
  }
  if (record.requested_provider_id !== requestedProviderId) {
    throw new TypeError("Account catalog provider correlation is invalid.");
  }
  const models = requireArray(record.models, "Account catalog models").map((value) => {
    const item = requireExactRecord(value, [
      "model_id",
      "classification",
      "owned_by",
      "created_at",
      "context_facts",
    ]);
    const classification = requireString(
      item.classification,
      1,
      64,
      "Account model classification",
    );
    if (
      classification !== "recommended" &&
      classification !== "adapter_supported" &&
      classification !== "account_available"
    ) {
      throw new TypeError("Account model classification is invalid.");
    }
    const createdAt = item.created_at;
    if (
      createdAt !== null &&
      (typeof createdAt !== "number" ||
        !Number.isSafeInteger(createdAt) ||
        createdAt < 0 ||
        createdAt > 9_999_999_999)
    ) {
      throw new TypeError("Account model creation time is invalid.");
    }
    return {
      modelId: requireString(item.model_id, 1, 255, "Model identity"),
      classification: classification as ProviderAccountModelClassification,
      ownedBy: requireNullableString(item.owned_by, 255, "Model owner"),
      createdAt: createdAt as number | null,
      contextFacts: parseContextFacts(item.context_facts),
    };
  });
  if (models.length > 256 || (state === "unavailable" && models.length > 0)) {
    throw new TypeError("Account catalog model list is invalid.");
  }
  if (state === "ready" && record.reason !== null) {
    throw new TypeError("Ready account catalog contains an unavailable reason.");
  }
  return {
    state,
    reason: requireNullableString(record.reason, 1_024, "Account catalog reason"),
    requestedProviderId,
    providerId: requireNullableIdentity(record.provider_id, "Provider identity"),
    providerPluginId: requireNullableIdentity(
      record.provider_plugin_id,
      "Provider plugin identity",
    ),
    capabilityName: requireNullableString(
      record.capability_name,
      MAX_IDENTITY_LENGTH,
      "Capability identity",
    ),
    providerClass: requireNullableString(
      record.provider_class,
      MAX_IDENTITY_LENGTH,
      "Provider class",
    ),
    dataEgressClass: requireNullableString(
      record.data_egress_class,
      MAX_IDENTITY_LENGTH,
      "Data egress class",
    ),
    connectionTypeId: requireNullableIdentity(
      record.connection_type_id,
      "Connection type identity",
    ),
    providerArtifactDigest: requireNullableDigest(
      record.provider_artifact_digest,
      "Provider artifact digest",
    ),
    models,
  };
}
