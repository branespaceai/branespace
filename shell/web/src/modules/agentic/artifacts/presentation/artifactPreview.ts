import hljs from "highlight.js/lib/common";

import type { AgentSessionTurn, ImportedLocalArtifact } from "../../../../contracts/agents/agentic";

export const MAX_SOURCE_HIGHLIGHT_CHARACTERS = 100_000;

export interface ConversationArtifactPreviewItem {
  readonly turnId: string;
  readonly artifact: ImportedLocalArtifact;
  /** Another conversation's artifact, resolved by its caller; defaults to this view's. */
  readonly sessionId?: string;
}

export interface ArtifactSourceLanguage {
  readonly id: string;
  readonly label: string;
}

export interface ConversationArtifactPreviewSource {
  readonly turns: readonly {
    readonly turnId: string;
    readonly acceptedEventSequence: number;
    readonly attachments: readonly (ImportedLocalArtifact & {
      readonly position: number;
    })[];
    readonly acquiredArtifacts?: readonly (ImportedLocalArtifact & { readonly position: number })[];
    readonly outputArtifacts: readonly (ImportedLocalArtifact & {
      readonly position: number;
    })[];
  }[];
}

const SOURCE_LANGUAGE_BY_EXTENSION: Readonly<
  Record<string, ArtifactSourceLanguage>
> = {
  bash: language("bash", "Bash"),
  c: language("c", "C"),
  cc: language("cpp", "C++"),
  cpp: language("cpp", "C++"),
  cs: language("csharp", "C#"),
  css: language("css", "CSS"),
  cxx: language("cpp", "C++"),
  cfg: language("ini", "Configuration"),
  conf: language("ini", "Configuration"),
  diff: language("diff", "Diff"),
  go: language("go", "Go"),
  graphql: language("graphql", "GraphQL"),
  h: language("cpp", "C/C++"),
  hpp: language("cpp", "C++"),
  htm: language("xml", "HTML"),
  html: language("xml", "HTML"),
  ini: language("ini", "INI"),
  java: language("java", "Java"),
  js: language("javascript", "JavaScript"),
  json: language("json", "JSON"),
  jsx: language("javascript", "JSX"),
  kt: language("kotlin", "Kotlin"),
  kts: language("kotlin", "Kotlin"),
  lua: language("lua", "Lua"),
  m: language("objectivec", "Objective-C"),
  makefile: language("makefile", "Makefile"),
  md: language("markdown", "Markdown"),
  mjs: language("javascript", "JavaScript"),
  mm: language("objectivec", "Objective-C++"),
  patch: language("diff", "Diff"),
  php: language("php", "PHP"),
  pl: language("perl", "Perl"),
  py: language("python", "Python"),
  r: language("r", "R"),
  rb: language("ruby", "Ruby"),
  rs: language("rust", "Rust"),
  properties: language("ini", "Properties"),
  scss: language("scss", "SCSS"),
  sh: language("bash", "Shell"),
  sql: language("sql", "SQL"),
  swift: language("swift", "Swift"),
  toml: language("ini", "TOML"),
  ts: language("typescript", "TypeScript"),
  tsx: language("typescript", "TSX"),
  vb: language("vbnet", "Visual Basic"),
  wasm: language("wasm", "WebAssembly"),
  xml: language("xml", "XML"),
  yaml: language("yaml", "YAML"),
  yml: language("yaml", "YAML"),
  zsh: language("bash", "Z shell"),
};

const SOURCE_LANGUAGE_BY_MEDIA_TYPE: Readonly<
  Record<string, ArtifactSourceLanguage>
> = {
  "application/graphql": language("graphql", "GraphQL"),
  "application/ecmascript": language("javascript", "JavaScript"),
  "application/javascript": language("javascript", "JavaScript"),
  "application/json": language("json", "JSON"),
  "application/ld+json": language("json", "JSON-LD"),
  "application/sql": language("sql", "SQL"),
  "application/toml": language("ini", "TOML"),
  "application/typescript": language("typescript", "TypeScript"),
  "application/xhtml+xml": language("xml", "XHTML"),
  "application/x-javascript": language("javascript", "JavaScript"),
  "application/x-httpd-php": language("php", "PHP"),
  "application/xml": language("xml", "XML"),
  "application/x-sh": language("bash", "Shell"),
  "application/x-toml": language("ini", "TOML"),
  "application/x-typescript": language("typescript", "TypeScript"),
  "application/x-yaml": language("yaml", "YAML"),
  "application/yaml": language("yaml", "YAML"),
  "image/svg+xml": language("xml", "SVG"),
  "text/css": language("css", "CSS"),
  "text/html": language("xml", "HTML"),
  "text/javascript": language("javascript", "JavaScript"),
  "text/jsx": language("javascript", "JSX"),
  "text/markdown": language("markdown", "Markdown"),
  "text/x-c": language("c", "C"),
  "text/x-c++": language("cpp", "C++"),
  "text/x-csharp": language("csharp", "C#"),
  "text/x-go": language("go", "Go"),
  "text/x-java-source": language("java", "Java"),
  "text/x-python": language("python", "Python"),
  "text/x-ruby": language("ruby", "Ruby"),
  "text/x-rust": language("rust", "Rust"),
  "text/x-shellscript": language("bash", "Shell"),
  "text/x-sql": language("sql", "SQL"),
  "text/yaml": language("yaml", "YAML"),
};

/**
 * Build the bounded Shell projection used by file-to-file preview navigation.
 *
 * Turns use their durable acceptance sequence. Each turn presents user inputs
 * before Agent outputs, with the contract position as the order inside either
 * role. An immutable version inherited by later turns appears only once,
 * matching the transcript's duplicate-suppression rule.
 */
export function conversationArtifactPreviewSequence(
  view: ConversationArtifactPreviewSource | undefined,
): readonly ConversationArtifactPreviewItem[] {
  if (view === undefined) return [];
  const seenVersionIds = new Set<string>();
  const result: ConversationArtifactPreviewItem[] = [];
  const orderedTurns = view.turns
    .map((turn, sourceIndex) => ({ turn, sourceIndex }))
    .sort(
      (left, right) =>
        left.turn.acceptedEventSequence - right.turn.acceptedEventSequence ||
        left.turn.turnId.localeCompare(right.turn.turnId) ||
        left.sourceIndex - right.sourceIndex,
    );
  for (const { turn } of orderedTurns) {
    for (const artifact of [
      ...orderedByPosition(turn.attachments),
      ...orderedByPosition(turn.acquiredArtifacts ?? []),
      ...orderedByPosition(turn.outputArtifacts),
    ]) {
      if (seenVersionIds.has(artifact.versionId)) continue;
      seenVersionIds.add(artifact.versionId);
      result.push({ turnId: turn.turnId, artifact });
    }
  }
  return result;
}

/** Match the file order and first-turn visibility of the open conversation's file viewer. */
export function firstPreviewableAcquisition(view: ConversationArtifactPreviewSource | undefined, turn: AgentSessionTurn) {
  const versions = new Set(conversationArtifactPreviewSequence(view)
    .filter(item => item.turnId === turn.turnId)
    .map(item => item.artifact.versionId));
  return orderedByPosition(turn.acquiredArtifacts ?? []).find(file =>
    file.sessionId === turn.sessionId && file.turnId === turn.turnId && versions.has(file.versionId));
}

export function artifactSourceLanguage(
  artifact: Pick<ImportedLocalArtifact, "displayName" | "mediaType">,
): ArtifactSourceLanguage | undefined {
  const extension = fileExtension(artifact.displayName);
  const byExtension = SOURCE_LANGUAGE_BY_EXTENSION[extension];
  if (byExtension !== undefined && hljs.getLanguage(byExtension.id)) {
    return byExtension;
  }
  const mediaType = artifact.mediaType.split(";", 1)[0]?.trim().toLowerCase();
  if (mediaType === undefined) return undefined;
  const byMediaType =
    SOURCE_LANGUAGE_BY_MEDIA_TYPE[mediaType] ??
    (mediaType.endsWith("+json")
      ? language("json", "JSON")
      : mediaType.endsWith("+xml")
        ? language("xml", "XML")
        : undefined);
  return byMediaType !== undefined && hljs.getLanguage(byMediaType.id)
    ? byMediaType
    : undefined;
}

/**
 * Render literal, bounded source into an existing code element. Highlight.js
 * receives text only and escapes source tokens before adding its span markup.
 * Unknown languages and large previews remain exact, unhighlighted text.
 */
export function renderArtifactTextSource(
  target: HTMLElement,
  source: string,
  artifact: Pick<ImportedLocalArtifact, "displayName" | "mediaType">,
): ArtifactSourceLanguage | undefined {
  resetArtifactTextSource(target, source);
  const sourceLanguage = artifactSourceLanguage(artifact);
  if (
    sourceLanguage === undefined ||
    source.length > MAX_SOURCE_HIGHLIGHT_CHARACTERS
  ) {
    return undefined;
  }
  target.classList.add(`language-${sourceLanguage.id}`);
  try {
    hljs.highlightElement(target);
    return sourceLanguage;
  } catch {
    resetArtifactTextSource(target, source);
    return undefined;
  }
}

export function resetArtifactTextSource(
  target: HTMLElement,
  source = "",
): void {
  target.className = "agentic-artifact-dialog__text";
  target.removeAttribute("data-highlighted");
  target.textContent = source;
}

function orderedByPosition<T extends { readonly position: number }>(
  artifacts: readonly T[],
): readonly T[] {
  return artifacts
    .map((artifact, sourceIndex) => ({ artifact, sourceIndex }))
    .sort(
      (left, right) =>
        left.artifact.position - right.artifact.position ||
        left.sourceIndex - right.sourceIndex,
    )
    .map(({ artifact }) => artifact);
}

function language(id: string, label: string): ArtifactSourceLanguage {
  return { id, label };
}

function fileExtension(displayName: string): string {
  const normalized = displayName.trim().toLowerCase();
  if (normalized === "makefile") return "makefile";
  const separator = normalized.lastIndexOf(".");
  return separator < 0 ? "" : normalized.slice(separator + 1);
}
