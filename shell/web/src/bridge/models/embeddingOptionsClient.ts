import type { EmbeddingModelOptionCatalog } from "../../contracts/agents/agentic";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

const IDENTITY = /^[a-z0-9]+(?:[._-][a-z0-9]+)*$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const MAX_COLLECTION = 2_048;
const MAX_IDENTITY_LENGTH = 255;
const MODEL_EMBED_CAPABILITY = "model.embed";

export async function listEmbeddingModelOptions(
  client: TrustedRouteClient,
  providerId: string,
  signal: AbortSignal | undefined,
): Promise<EmbeddingModelOptionCatalog> {
  const exactProviderId = requireIdentity(providerId, "Embedding provider identity");
  return parseEmbeddingModelOptions(
    await client.get(
      `/api/v1/model-provider-options/${encodeURIComponent(exactProviderId)}?max_options=256`,
      {
        signal,
        acceptedStatuses: [503],
        maxResponseBytes: 2_097_152,
      },
    ),
    exactProviderId,
  );
}

function parseEmbeddingModelOptions(
  value: unknown,
  requestedProviderId: string,
): EmbeddingModelOptionCatalog {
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
    "options",
  ]);
  const state = requireString(record.state, 1, 32, "Embedding options state");
  if (state !== "ready" && state !== "unavailable") {
    throw new TypeError("Embedding options state is invalid.");
  }
  if (record.requested_provider_id !== requestedProviderId) {
    throw new TypeError("Embedding options provider correlation is invalid.");
  }
  const providerId = requireNullableIdentity(record.provider_id, "Provider identity");
  const providerPluginId = requireNullableIdentity(
    record.provider_plugin_id,
    "Provider plugin identity",
  );
  const capabilityName = requireNullableString(
    record.capability_name,
    MAX_IDENTITY_LENGTH,
    "Provider capability",
  );
  const options = requireArray(record.options, "Embedding options").map((value) => {
    const item = requireExactRecord(value, [
      "model_id",
      "availability",
      "vector_space_digest",
      "vector_space",
      "context_facts",
    ]);
    const modelId = requireString(
      item.model_id,
      1,
      MAX_IDENTITY_LENGTH,
      "Embedding model identity",
    );
    const availability = requireString(
      item.availability,
      1,
      64,
      "Embedding model availability",
    );
    const digest = requireNullableDigest(
      item.vector_space_digest,
      "Embedding vector-space digest",
    );
    const vectorSpace = requireRecord(item.vector_space, "Embedding vector space");
    if (
      item.context_facts !== null ||
      digest === null ||
      (vectorSpace.schema_id !== "model.embed.vector_space.v1" &&
        vectorSpace.schema_id !== "model.embed.multimodal.vector_space.v1") ||
      vectorSpace.provider_id !== requestedProviderId ||
      vectorSpace.provider_plugin_id !== providerPluginId ||
      vectorSpace.model_id !== modelId ||
      typeof vectorSpace.dimensions !== "number" ||
      !Number.isSafeInteger(vectorSpace.dimensions) ||
      vectorSpace.dimensions < 1 ||
      vectorSpace.dimensions > 8_192
    ) {
      throw new TypeError("Embedding vector-space correlation is invalid.");
    }
    return {
      modelId,
      availability,
      vectorSpaceDigest: digest,
      dimensions: vectorSpace.dimensions,
    };
  });
  if (state === "ready") {
    if (
      record.reason !== null ||
      providerId !== requestedProviderId ||
      providerPluginId === null ||
      capabilityName !== MODEL_EMBED_CAPABILITY
    ) {
      throw new TypeError("Ready embedding options are not exactly correlated.");
    }
  } else if (options.length > 0) {
    throw new TypeError("Unavailable embedding options contain options.");
  }
  return {
    state,
    reason: requireNullableString(record.reason, 1_024, "Embedding options reason"),
    requestedProviderId,
    providerId,
    providerPluginId,
    capabilityName,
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
    connectionTypeId: requireNullableString(
      record.connection_type_id,
      MAX_IDENTITY_LENGTH,
      "Connection type",
    ),
    providerArtifactDigest: requireNullableDigest(
      record.provider_artifact_digest,
      "Provider artifact digest",
    ),
    options,
  };
}

function requireExactRecord(
  value: unknown,
  keys: readonly string[],
): Record<string, unknown> {
  const record = requireRecord(value, "Core projection");
  const actual = Object.keys(record);
  if (
    actual.length !== keys.length ||
    !keys.every((key) => Object.hasOwn(record, key))
  ) {
    throw new TypeError("Core projection shape is invalid.");
  }
  return record;
}

function requireRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value as Record<string, unknown>;
}

function requireArray(value: unknown, label: string): readonly unknown[] {
  if (!Array.isArray(value) || value.length > MAX_COLLECTION) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireString(
  value: unknown,
  minimum: number,
  maximum: number,
  label: string,
): string {
  if (
    typeof value !== "string" ||
    value.length < minimum ||
    value.length > maximum ||
    value !== value.trim() ||
    value.includes("\0")
  ) {
    throw new TypeError(`${label} is invalid.`);
  }
  return value;
}

function requireNullableString(
  value: unknown,
  maximum: number,
  label: string,
): string | null {
  return value === null ? null : requireString(value, 1, maximum, label);
}

function requireIdentity(value: unknown, label: string): string {
  const exact = requireString(value, 1, MAX_IDENTITY_LENGTH, label);
  if (!IDENTITY.test(exact)) throw new TypeError(`${label} is invalid.`);
  return exact;
}

function requireNullableIdentity(value: unknown, label: string): string | null {
  return value === null ? null : requireIdentity(value, label);
}

function requireNullableDigest(value: unknown, label: string): string | null {
  if (value === null) return null;
  const digest = requireString(value, 71, 71, label);
  if (!DIGEST.test(digest)) throw new TypeError(`${label} is invalid.`);
  return digest;
}
