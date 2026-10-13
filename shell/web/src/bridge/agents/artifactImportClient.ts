import type {
  ImportedLocalArtifact,
  LocalArtifactImportInput,
  LocalArtifactImportOutcome,
} from "../../contracts/agents/agentic";
import {
  requireBoundedText,
  requireExactRecord,
  requireNullableString,
  requireString,
} from "./agenticProjectionValidation";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";
import { ApiClientError } from "../transport/apiClient";

const ARTIFACT_IMPORT_CONTENT_TYPE =
  "application/vnd.branespace.artifact-import.v1";
const MAX_ARTIFACT_BYTES = 16 * 1024 * 1024;
const MAX_ARTIFACT_METADATA_BYTES = 4_096;

export async function importLocalArtifact(
  client: TrustedRouteClient,
  input: LocalArtifactImportInput,
  signal: AbortSignal | undefined,
): Promise<LocalArtifactImportOutcome> {
  let envelope: Blob;
  let idempotencyKey: string;
  try {
    envelope = encodeArtifactImport(input);
    idempotencyKey = crypto.randomUUID();
  } catch {
    // This boundary precedes transport. Response parsing below must retain
    // uncertainty because the import may already have committed.
    throw new ApiClientError("The file import could not be prepared locally.", "invalid_request");
  }
  return parseArtifactImport(
    await client.postBinary("/api/v1/artifact-imports", {
      signal,
      headers: { "Idempotency-Key": idempotencyKey },
      acceptedStatuses: [202, 409],
      maxResponseBytes: 65_536,
      contentType: ARTIFACT_IMPORT_CONTENT_TYPE,
      body: envelope,
    }),
  );
}

export function encodeArtifactImport(input: LocalArtifactImportInput): Blob {
  if (!(input.content instanceof Blob) || input.content.size > MAX_ARTIFACT_BYTES) {
    throw new TypeError("Artifact content exceeds the Shell import bound.");
  }
  const displayName = requireBoundedText(
    input.displayName,
    255,
    "Artifact display name",
  );
  const mediaType = requireBoundedText(input.mediaType, 127, "Artifact media type");
  const metadata = new TextEncoder().encode(
    JSON.stringify({ display_name: displayName, media_type: mediaType }),
  );
  if (metadata.byteLength < 1 || metadata.byteLength > MAX_ARTIFACT_METADATA_BYTES) {
    throw new TypeError("Artifact metadata exceeds the Shell import bound.");
  }
  const length = new Uint8Array(4);
  new DataView(length.buffer).setUint32(0, metadata.byteLength, false);
  return new Blob([length, metadata, input.content], {
    type: ARTIFACT_IMPORT_CONTENT_TYPE,
  });
}

function parseArtifactImport(value: unknown): LocalArtifactImportOutcome {
  const record = requireExactRecord(value, [
    "command_name",
    "command_origin",
    "result_state",
    "result_reason",
    "idempotency_state",
    "idempotency_reason",
    "idempotency_record_state",
    "idempotency_failure_category",
    "idempotency_failure_reason",
    "artifact_id",
    "artifact",
  ]);
  if (
    record.command_name !== "kernel.artifacts.import" ||
    record.command_origin !== "local.http"
  ) {
    throw new TypeError("Artifact import response correlation is invalid.");
  }
  const artifactId = requireNullableString(
    record.artifact_id,
    255,
    "Artifact identity",
  );
  let artifact: ImportedLocalArtifact | null = null;
  if (record.artifact !== null) {
    const item = requireExactRecord(record.artifact, [
      "artifact_id",
      "version_id",
      "content_object_id",
      "content_size_bytes",
      "artifact_version_relation_id",
      "version_content_relation_id",
      "display_name",
      "media_type",
    ]);
    const contentSize = item.content_size_bytes;
    if (
      typeof contentSize !== "number" ||
      !Number.isSafeInteger(contentSize) ||
      contentSize < 0 ||
      contentSize > MAX_ARTIFACT_BYTES
    ) {
      throw new TypeError("Artifact import content size is invalid.");
    }
    artifact = {
      artifactId: requireString(item.artifact_id, 1, 255, "Artifact identity"),
      versionId: requireString(item.version_id, 1, 255, "Artifact version"),
      contentObjectId: requireString(
        item.content_object_id,
        64,
        64,
        "Artifact content object",
      ),
      contentSizeBytes: contentSize,
      displayName: requireBoundedText(item.display_name, 255, "Artifact display name"),
      mediaType: requireString(item.media_type, 1, 127, "Artifact media type"),
    };
    requireString(
      item.artifact_version_relation_id,
      1,
      255,
      "Artifact version relation",
    );
    requireString(
      item.version_content_relation_id,
      1,
      255,
      "Artifact content relation",
    );
    if (artifactId !== artifact.artifactId) {
      throw new TypeError("Artifact import identity correlation is invalid.");
    }
  }
  const resultState = requireString(record.result_state, 1, 64, "Import state");
  if (resultState === "completed" && artifact === null) {
    throw new TypeError("Completed artifact import has no artifact.");
  }
  for (const [candidate, label] of [
    [record.idempotency_state, "Idempotency state"],
    [record.idempotency_reason, "Idempotency reason"],
    [record.idempotency_record_state, "Idempotency record state"],
    [record.idempotency_failure_category, "Idempotency failure category"],
    [record.idempotency_failure_reason, "Idempotency failure reason"],
  ] as const) {
    requireNullableString(candidate, 1_024, label);
  }
  return {
    resultState,
    resultReason: requireString(record.result_reason, 1, 1_024, "Import reason"),
    artifactId,
    artifact,
  };
}
