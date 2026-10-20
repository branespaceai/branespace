import type { ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import { setUiTooltip } from "../../../../host/ui/tooltipOverlay";
import { clearNode, element, type WorkspaceElements } from "../../workspace/view";

const SAFE_RASTER_PREVIEW_TYPES = new Set([
  "image/avif",
  "image/bmp",
  "image/gif",
  "image/jpeg",
  "image/png",
  "image/webp",
]);
const TEXT_PREVIEW_APPLICATION_TYPES = new Set([
  "application/ecmascript",
  "application/graphql",
  "application/javascript",
  "application/json",
  "application/sql",
  "application/toml",
  "application/typescript",
  "application/x-httpd-php",
  "application/x-javascript",
  "application/x-sh",
  "application/x-toml",
  "application/x-typescript",
  "application/x-yaml",
  "application/xhtml+xml",
  "application/xml",
  "application/yaml",
  "image/svg+xml",
]);
const TEXT_PREVIEW_EXTENSIONS = new Set([
  "asm",
  "bash",
  "c",
  "cc",
  "cfg",
  "conf",
  "cpp",
  "cs",
  "css",
  "csv",
  "cxx",
  "diff",
  "go",
  "graphql",
  "h",
  "hpp",
  "htm",
  "html",
  "ini",
  "java",
  "js",
  "json",
  "jsx",
  "kt",
  "log",
  "lua",
  "m",
  "md",
  "mm",
  "patch",
  "php",
  "pl",
  "properties",
  "ps1",
  "py",
  "r",
  "rb",
  "rs",
  "scss",
  "sh",
  "sql",
  "swift",
  "tex",
  "toml",
  "ts",
  "tsx",
  "txt",
  "xml",
  "yaml",
  "yml",
  "zsh",
]);

export const MAX_TEXT_ARTIFACT_PREVIEW_BYTES = 256 * 1024;
export const MAX_TEXT_ARTIFACT_PREVIEW_LINES = 4_000;

export type ArtifactPreviewKind = "image" | "pdf" | "text" | "download";

export interface TextArtifactPreview {
  readonly text: string;
  readonly truncated: boolean;
}

export function supportsSafeRasterPreview(mediaType: string): boolean {
  return SAFE_RASTER_PREVIEW_TYPES.has(normalizeMediaType(mediaType));
}

export function artifactPreviewKind(
  artifact: Pick<ImportedLocalArtifact, "displayName" | "mediaType">,
): ArtifactPreviewKind {
  const mediaType = normalizeMediaType(artifact.mediaType);
  if (SAFE_RASTER_PREVIEW_TYPES.has(mediaType)) return "image";
  if (mediaType === "application/pdf") return "pdf";
  if (
    mediaType.startsWith("text/") ||
    TEXT_PREVIEW_APPLICATION_TYPES.has(mediaType) ||
    mediaType.endsWith("+json") ||
    mediaType.endsWith("+xml") ||
    TEXT_PREVIEW_EXTENSIONS.has(fileExtension(artifact.displayName))
  ) {
    return "text";
  }
  return "download";
}

export async function readTextArtifactPreview(
  content: Blob,
): Promise<TextArtifactPreview> {
  const byteTruncated = content.size > MAX_TEXT_ARTIFACT_PREVIEW_BYTES;
  const bytes = new Uint8Array(
    await content.slice(0, MAX_TEXT_ARTIFACT_PREVIEW_BYTES).arrayBuffer(),
  );
  let text: string;
  try {
    text = decodeUtf8Preview(bytes, byteTruncated);
  } catch {
    throw new TypeError("The text preview is not valid UTF-8.");
  }
  let lineEnd = text.length;
  let lineCount = 1;
  for (let index = 0; index < text.length; index += 1) {
    if (text.charCodeAt(index) !== 10) continue;
    lineCount += 1;
    if (lineCount > MAX_TEXT_ARTIFACT_PREVIEW_LINES) {
      lineEnd = index;
      break;
    }
  }
  return {
    text: text.slice(0, lineEnd),
    truncated: byteTruncated || lineEnd < text.length,
  };
}

export async function hasRecognizablePdfHeader(
  content: Blob,
): Promise<boolean> {
  const bytes = new Uint8Array(await content.slice(0, 1_024).arrayBuffer());
  const signature = [0x25, 0x50, 0x44, 0x46, 0x2d];
  outer: for (
    let index = 0;
    index <= bytes.length - signature.length;
    index += 1
  ) {
    for (let offset = 0; offset < signature.length; offset += 1) {
      if (bytes[index + offset] !== signature[offset]) continue outer;
    }
    return true;
  }
  return false;
}

function normalizeMediaType(mediaType: string): string {
  return mediaType.toLowerCase().split(";", 1)[0]?.trim() ?? "";
}

function fileExtension(displayName: string): string {
  return displayName.match(/\.([a-z0-9]{1,12})$/i)?.[1]?.toLowerCase() ?? "";
}

function decodeUtf8Preview(
  bytes: Uint8Array,
  mayEndMidCharacter: boolean,
): string {
  const decoder = () => new TextDecoder("utf-8", { fatal: true });
  if (!mayEndMidCharacter) return decoder().decode(bytes);
  for (let trim = 0; trim <= Math.min(3, bytes.length); trim += 1) {
    try {
      return decoder().decode(bytes.subarray(0, bytes.length - trim));
    } catch {
      // A bounded byte preview may end in the middle of one UTF-8 character.
    }
  }
  throw new TypeError("The text preview is not valid UTF-8.");
}

export function createAttachmentPreviewUrl(file: File): string | undefined {
  if (
    !supportsSafeRasterPreview(file.type) ||
    typeof URL.createObjectURL !== "function"
  ) {
    return undefined;
  }
  try {
    return URL.createObjectURL(file);
  } catch {
    return undefined;
  }
}

export function revokeAttachmentPreviewUrl(previewUrl: string): void {
  if (typeof URL.revokeObjectURL !== "function") {
    return;
  }
  URL.revokeObjectURL(previewUrl);
}

export function renderAttachments(
  elements: WorkspaceElements,
  attachments: readonly ImportedLocalArtifact[],
  previewUrls: ReadonlyMap<string, string>,
): void {
  clearNode(elements.attachmentList);
  for (const artifact of attachments) {
    const previewUrl = previewUrls.get(artifact.artifactId);
    const item = element("li", "agentic-attachment-item");
    item.dataset.previewKind = previewUrl === undefined ? "file" : "image";
    setUiTooltip(
      item,
      `${artifact.displayName} · ${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)}`,
    );

    const visual = element("div", "agentic-attachment-preview");
    visual.setAttribute("aria-hidden", "true");
    if (previewUrl === undefined) {
      renderFileGlyph(visual, artifact);
    } else {
      const image = document.createElement("img");
      image.className = "agentic-attachment-preview__image";
      image.alt = "";
      image.decoding = "async";
      image.draggable = false;
      image.src = previewUrl;
      image.addEventListener(
        "error",
        () => renderFileGlyph(visual, artifact),
        { once: true },
      );
      visual.append(image);
    }

    const copy = element("div", "agentic-attachment-copy");
    copy.append(
      element("strong", "agentic-attachment-name", artifact.displayName),
      element(
        "span",
        "agentic-attachment-meta",
        humanFileSize(artifact.contentSizeBytes),
      ),
    );
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "br-button agentic-attachment-remove";
    remove.dataset.variant = "quiet";
    remove.textContent = "×";
    remove.dataset.artifactId = artifact.artifactId;
    setUiTooltip(
      remove,
      `Remove ${artifact.displayName} before sending. ` +
        "The imported file remains stored in Branespace.",
    );
    remove.setAttribute(
      "aria-label",
      `Remove ${artifact.displayName} before sending`,
    );
    item.append(visual, copy, remove);
    elements.attachmentList.append(item);
  }
}

function renderFileGlyph(
  visual: HTMLElement,
  artifact: ImportedLocalArtifact,
): void {
  visual.replaceChildren(
    element(
      "span",
      "agentic-attachment-preview__file-type",
      attachmentTypeLabel(artifact),
    ),
  );
}

export function attachmentTypeLabel(artifact: ImportedLocalArtifact): string {
  const extension = artifact.displayName.match(/\.([a-z0-9]{1,5})$/i)?.[1];
  if (extension !== undefined) {
    return extension.toUpperCase();
  }
  const subtype = artifact.mediaType.split("/", 2)[1]?.split(/[;+]/, 1)[0];
  if (subtype !== undefined && subtype.length <= 5) {
    return subtype.toUpperCase();
  }
  return "FILE";
}

export function humanFileSize(size: number): string {
  if (size < 1_024) {
    return `${size} ${size === 1 ? "byte" : "bytes"}`;
  }
  if (size < 1_024 * 1_024) {
    return `${(size / 1_024).toFixed(1)} KiB`;
  }
  return `${(size / (1_024 * 1_024)).toFixed(1)} MiB`;
}
