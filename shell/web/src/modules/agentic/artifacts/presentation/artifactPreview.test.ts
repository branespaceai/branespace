import { describe, expect, test } from "vitest";

import type { ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import {
  artifactSourceLanguage,
  conversationArtifactPreviewSequence,
  MAX_SOURCE_HIGHLIGHT_CHARACTERS,
  renderArtifactTextSource,
} from "./artifactPreview";

describe("agentic artifact preview projection", () => {
  test("orders durable files by turn and role while deduplicating exact versions", () => {
    const first = positionedArtifact("first.txt", "text/plain", "1", 2);
    const earlier = positionedArtifact("earlier.cpp", "text/x-c", "2", 1);
    const output = positionedArtifact("output.pdf", "application/pdf", "3", 1);
    const newerVersion = positionedArtifact("newer.txt", "text/plain", "4", 1);

    const sequence = conversationArtifactPreviewSequence({
      turns: [
        {
          turnId: "turn-later",
          acceptedEventSequence: 20,
          attachments: [{ ...earlier }, { ...first }],
          outputArtifacts: [output, newerVersion],
        },
        {
          turnId: "turn-earlier",
          acceptedEventSequence: 10,
          attachments: [{ ...earlier, position: 1 }],
          outputArtifacts: [],
        },
      ],
    });

    expect(
      sequence.map(({ turnId, artifact }) => [turnId, artifact.displayName]),
    ).toEqual([
      ["turn-earlier", "earlier.cpp"],
      ["turn-later", "first.txt"],
      ["turn-later", "output.pdf"],
      ["turn-later", "newer.txt"],
    ]);
  });

  test.each([
    ["HELLO.CPP", "text/x-c", "cpp"],
    ["component.tsx", "application/octet-stream", "typescript"],
    ["theme.scss", "text/plain", "scss"],
    ["payload", "application/problem+json", "json"],
    ["document", "application/xhtml+xml", "xml"],
    ["script.zsh", "text/plain", "bash"],
  ])("maps %s deterministically to %s", (displayName, mediaType, expected) => {
    expect(
      artifactSourceLanguage({ displayName, mediaType })?.id,
    ).toBe(expected);
  });

  test("highlights bounded source while keeping hostile markup inert and exact", () => {
    const source =
      '<script>window.hacked = true</script>\n<img src=x onerror="alert(1)">';
    const target = document.createElement("code");

    const sourceLanguage = renderArtifactTextSource(target, source, {
      displayName: "unsafe.html",
      mediaType: "text/html",
    });

    expect(sourceLanguage?.id).toBe("xml");
    expect(target.classList.contains("hljs")).toBe(true);
    expect(target.textContent).toBe(source);
    expect(target.querySelector("script, img")).toBeNull();
    expect(
      [...target.querySelectorAll("*")].every(
        (element) => element.tagName === "SPAN",
      ),
    ).toBe(true);
  });

  test("resets reused DOM and leaves unknown or oversized source as plain text", () => {
    const target = document.createElement("code");
    renderArtifactTextSource(target, "const answer = 42;", {
      displayName: "answer.ts",
      mediaType: "text/typescript",
    });
    expect(target.classList.contains("hljs")).toBe(true);

    const unknown = "plain text";
    expect(
      renderArtifactTextSource(target, unknown, {
        displayName: "notes.txt",
        mediaType: "text/plain",
      }),
    ).toBeUndefined();
    expect(target.className).toBe("agentic-artifact-dialog__text");
    expect(target.textContent).toBe(unknown);
    expect(target.querySelector("span")).toBeNull();

    const oversized = "x".repeat(MAX_SOURCE_HIGHLIGHT_CHARACTERS + 1);
    expect(
      renderArtifactTextSource(target, oversized, {
        displayName: "large.py",
        mediaType: "text/x-python",
      }),
    ).toBeUndefined();
    expect(target.className).toBe("agentic-artifact-dialog__text");
    expect(target.textContent).toBe(oversized);
  });
});

function positionedArtifact(
  displayName: string,
  mediaType: string,
  identity: string,
  position: number,
): ImportedLocalArtifact & { readonly position: number } {
  return {
    artifactId: `brane_${identity.repeat(32)}`,
    versionId: `brane_${identity.repeat(32)}`,
    contentObjectId: identity.repeat(64),
    displayName,
    mediaType,
    contentSizeBytes: 1,
    position,
  };
}
