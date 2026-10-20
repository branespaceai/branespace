import { describe, expect, test } from "vitest";

import type { ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import {
  artifactPreviewKind,
  hasRecognizablePdfHeader,
  MAX_TEXT_ARTIFACT_PREVIEW_BYTES,
  MAX_TEXT_ARTIFACT_PREVIEW_LINES,
  readTextArtifactPreview,
} from "./attachments";

describe("agentic artifact preview classification", () => {
  test.each([
    ["photo.png", "image/png; charset=binary", "image"],
    ["paper.pdf", "application/pdf", "pdf"],
    ["HELLO.CPP", "text/x-c", "text"],
    ["script.ts", "application/octet-stream", "text"],
    ["page.html", "text/html", "text"],
    ["diagram.svg", "image/svg+xml", "text"],
    ["data.bin", "application/octet-stream", "download"],
    [
      "document.docx",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "download",
    ],
  ] as const)(
    "classifies %s with MIME %s",
    (displayName, mediaType, expected) => {
      expect(artifactPreviewKind(artifact(displayName, mediaType))).toBe(
        expected,
      );
    },
  );

  test("bounds literal text by bytes without splitting a UTF-8 character", async () => {
    const prefix = "a".repeat(MAX_TEXT_ARTIFACT_PREVIEW_BYTES - 1);
    const preview = await readTextArtifactPreview(
      new Blob([prefix, "€", "tail"], { type: "text/plain" }),
    );

    expect(preview.text).toBe(prefix);
    expect(preview.truncated).toBe(true);
  });

  test("bounds literal text by lines", async () => {
    const content = Array.from(
      { length: MAX_TEXT_ARTIFACT_PREVIEW_LINES + 2 },
      (_, index) => `line ${index + 1}`,
    ).join("\n");
    const preview = await readTextArtifactPreview(
      new Blob([content], { type: "text/plain" }),
    );

    expect(preview.text.split("\n")).toHaveLength(
      MAX_TEXT_ARTIFACT_PREVIEW_LINES,
    );
    expect(preview.truncated).toBe(true);
  });

  test("rejects invalid UTF-8 instead of replacing bytes in source", async () => {
    await expect(
      readTextArtifactPreview(
        new Blob([new Uint8Array([0xc3, 0x28])], { type: "text/plain" }),
      ),
    ).rejects.toThrow("valid UTF-8");
  });

  test("requires a recognizable PDF header before invoking the local renderer", async () => {
    await expect(
      hasRecognizablePdfHeader(
        new Blob(["prefix\n%PDF-1.7\n"], { type: "application/pdf" }),
      ),
    ).resolves.toBe(true);
    await expect(
      hasRecognizablePdfHeader(
        new Blob(["<html>not a pdf</html>"], { type: "application/pdf" }),
      ),
    ).resolves.toBe(false);
  });
});

function artifact(
  displayName: string,
  mediaType: string,
): ImportedLocalArtifact {
  return {
    artifactId: `brane_${"1".repeat(32)}`,
    versionId: `brane_${"2".repeat(32)}`,
    contentObjectId: "3".repeat(64),
    displayName,
    mediaType,
    contentSizeBytes: 1,
  };
}
