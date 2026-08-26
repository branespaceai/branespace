import type { ImportedLocalArtifact } from "../../contracts/agentic";
import { clearNode, element, type WorkspaceElements } from "./view";

const SAFE_RASTER_PREVIEW_TYPES = new Set([
  "image/avif",
  "image/bmp",
  "image/gif",
  "image/jpeg",
  "image/png",
  "image/webp",
]);

export function createAttachmentPreviewUrl(file: File): string | undefined {
  if (
    !SAFE_RASTER_PREVIEW_TYPES.has(file.type.toLowerCase()) ||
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
    item.title = `${artifact.displayName} · ${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)}`;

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
    remove.className = "agentic-attachment-remove";
    remove.textContent = "Remove from this run";
    remove.dataset.artifactId = artifact.artifactId;
    remove.title = `Remove ${artifact.displayName}`;
    remove.setAttribute("aria-label", `Remove ${artifact.displayName} from this run`);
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

function attachmentTypeLabel(artifact: ImportedLocalArtifact): string {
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

function humanFileSize(size: number): string {
  if (size < 1_024) {
    return `${size} ${size === 1 ? "byte" : "bytes"}`;
  }
  if (size < 1_024 * 1_024) {
    return `${(size / 1_024).toFixed(1)} KiB`;
  }
  return `${(size / (1_024 * 1_024)).toFixed(1)} MiB`;
}
