import {
  MAX_SPATIAL_MESSAGE_FILE_ITEMS,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES,
  type SpatialSemanticFilePreview,
  type SpatialSemanticMedia,
  type SpatialSemanticMessagePresentation,
} from "../../../contracts/relevance/spatial";

const MAX_IDENTITY_LENGTH = 255;
const MAX_FILE_DISPLAY_NAME_LENGTH = 255;
const MAX_MEDIA_TYPE_LENGTH = 127;

function validateResolvedSpatialMedia(
  value: readonly SpatialSemanticMedia[],
  maximumItems: number,
  maximumBytes: number,
): readonly SpatialSemanticMedia[] {
  if (!Array.isArray(value) || value.length > maximumItems) {
    throw new TypeError("Spatial message media collection is invalid.");
  }
  const versionIds = new Set<string>();
  let contentBytes = 0;
  for (const item of value) {
    if (
      item === null ||
      typeof item !== "object" ||
      !boundedString(item.versionId, 1, MAX_IDENTITY_LENGTH) ||
      versionIds.has(item.versionId) ||
      !boundedString(item.displayName, 1, 512) ||
      !safeSpatialRasterMediaType(item.mediaType) ||
      !Number.isSafeInteger(item.contentSizeBytes) ||
      item.contentSizeBytes <= 0 ||
      item.contentSizeBytes > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      !(item.content instanceof Blob) ||
      item.content.size !== item.contentSizeBytes ||
      item.content.type.toLocaleLowerCase() !== item.mediaType.toLocaleLowerCase()
    ) {
      throw new TypeError("Spatial message media item is invalid.");
    }
    contentBytes += item.contentSizeBytes;
    if (contentBytes > maximumBytes) {
      throw new TypeError("Spatial message media byte bound was exceeded.");
    }
    versionIds.add(item.versionId);
  }
  return value;
}

export function validateResolvedSpatialMessagePresentation(
  value: SpatialSemanticMessagePresentation,
  maximumMediaItems: number,
  maximumBytes: number,
): SpatialSemanticMessagePresentation {
  if (
    value === null ||
    typeof value !== "object" ||
    !Array.isArray(value.files) ||
    !validSpatialFilePreviews(value.files)
  ) {
    throw new TypeError("Spatial message presentation is invalid.");
  }
  const media = validateResolvedSpatialMedia(
    value.media,
    maximumMediaItems,
    maximumBytes,
  ).map((item) => ({
    versionId: item.versionId,
    displayName: item.displayName,
    mediaType: item.mediaType,
    contentSizeBytes: item.contentSizeBytes,
    content: item.content,
  }));
  const files = value.files.map((file) => ({
    versionId: file.versionId,
    displayName: file.displayName,
    mediaType: file.mediaType,
  }));
  const filesByVersionId = new Map(
    files.map((file) => [file.versionId, file]),
  );
  for (const item of media) {
    const file = filesByVersionId.get(item.versionId);
    if (
      file === undefined ||
      file.displayName !== item.displayName ||
      file.mediaType !== item.mediaType
    ) {
      throw new TypeError("Spatial message media descriptor is invalid.");
    }
  }
  return { files, media };
}

function safeSpatialRasterMediaType(value: unknown): value is string {
  return typeof value === "string" &&
    value === value.trim() &&
    value === value.toLocaleLowerCase() &&
    !value.includes(";") && [
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
  ].includes(value);
}

function validSpatialFilePreviews(
  value: readonly SpatialSemanticFilePreview[] | undefined,
): boolean {
  if (value === undefined) {
    return true;
  }
  if (!Array.isArray(value) || value.length > MAX_SPATIAL_MESSAGE_FILE_ITEMS) {
    return false;
  }
  const versionIds = new Set<string>();
  for (const file of value) {
    if (
      file === null ||
      typeof file !== "object" ||
      !boundedString(file.versionId, 1, MAX_IDENTITY_LENGTH) ||
      versionIds.has(file.versionId) ||
      !boundedString(file.displayName, 1, MAX_FILE_DISPLAY_NAME_LENGTH) ||
      file.displayName !== file.displayName.trim() ||
      !boundedString(file.mediaType, 1, MAX_MEDIA_TYPE_LENGTH) ||
      file.mediaType !== file.mediaType.trim()
    ) {
      return false;
    }
    versionIds.add(file.versionId);
  }
  return true;
}

function boundedString(value: unknown, minimum: number, maximum: number): value is string {
  return (
    typeof value === "string" &&
    value.length >= minimum &&
    value.length <= maximum &&
    !value.includes("\0")
  );
}

