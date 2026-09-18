import DOMPurify from "dompurify";
import hljs from "highlight.js/lib/common";
import renderMathInElement from "katex/contrib/auto-render";
import { Marked } from "marked";

import "highlight.js/styles/github-dark-dimmed.css";
import "katex/dist/katex.min.css";

const MAX_MARKDOWN_BYTES = 262_144;
const MAX_HIGHLIGHTED_CODE_CHARACTERS = 100_000;
const MAX_MERMAID_CHARACTERS = 20_000;
const ALLOWED_MARKDOWN_TAGS = [
  "a",
  "abbr",
  "b",
  "blockquote",
  "br",
  "code",
  "del",
  "details",
  "div",
  "em",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "hr",
  "i",
  "input",
  "kbd",
  "li",
  "mark",
  "ol",
  "p",
  "pre",
  "s",
  "samp",
  "small",
  "span",
  "strong",
  "sub",
  "summary",
  "sup",
  "table",
  "tbody",
  "td",
  "tfoot",
  "th",
  "thead",
  "tr",
  "u",
  "ul",
  "var",
] as const;
const ALLOWED_MARKDOWN_ATTRIBUTES = [
  "aria-hidden",
  "aria-label",
  "checked",
  "class",
  "colspan",
  "disabled",
  "href",
  "open",
  "role",
  "rowspan",
  "start",
  "title",
  "type",
] as const;
const ALLOWED_MARKDOWN_CLASSES = new Set([
  "contains-task-list",
  "task-list-item",
  "task-list-item-checkbox",
]);
const ALLOWED_MERMAID_CLASSES = /^(?:language-mermaid|mermaid)$/u;
const ALLOWED_CODE_LANGUAGE_CLASS = /^language-[a-z0-9_+-]{1,48}$/u;

const parser = new Marked({
  async: false,
  breaks: true,
  gfm: true,
  pedantic: false,
  silent: false,
});

let mermaidRenderSequence = 0;
let mermaidRenderQueue: Promise<void> = Promise.resolve();
let mermaidModulePromise: Promise<typeof import("mermaid").default> | undefined;

/**
 * Render untrusted model Markdown into a bounded, sanitized DOM projection.
 *
 * The returned node owns no durable state. HTML is sanitized before insertion;
 * trusted renderers then decorate only text/code nodes inside the detached tree.
 */
export function renderRichMarkdown(source: string): HTMLElement {
  const root = document.createElement("div");
  root.className = "agentic-markdown";
  const bytes = new TextEncoder().encode(source).byteLength;
  if (bytes > MAX_MARKDOWN_BYTES) {
    root.classList.add("agentic-markdown--plain");
    root.textContent = source;
    root.dataset.renderingNotice = "Response is too large for rich rendering.";
    return root;
  }

  let rendered: string;
  try {
    rendered = parser.parse(source, { async: false }) as string;
  } catch {
    root.classList.add("agentic-markdown--plain");
    root.textContent = source;
    root.dataset.renderingNotice = "Markdown could not be rendered.";
    return root;
  }

  const fragment = DOMPurify.sanitize(rendered, {
    ALLOWED_ATTR: [...ALLOWED_MARKDOWN_ATTRIBUTES],
    ALLOWED_TAGS: [...ALLOWED_MARKDOWN_TAGS],
    ALLOW_DATA_ATTR: false,
    FORBID_ATTR: [
      "action",
      "autofocus",
      "formaction",
      "formmethod",
      "formtarget",
      "ping",
      "poster",
      "src",
      "srcset",
      "style",
    ],
    RETURN_DOM_FRAGMENT: true,
    SANITIZE_NAMED_PROPS: true,
  });
  normalizeSanitizedMarkup(fragment);
  root.append(fragment);
  renderCodeHighlights(root);
  renderMath(root);
  prepareMermaidDiagrams(root);
  return root;
}

function normalizeSanitizedMarkup(fragment: DocumentFragment): void {
  for (const element of fragment.querySelectorAll<HTMLElement>("[class]")) {
    const classes = [...element.classList].filter(
      (name) =>
        ALLOWED_MARKDOWN_CLASSES.has(name) ||
        ALLOWED_CODE_LANGUAGE_CLASS.test(name) ||
        ALLOWED_MERMAID_CLASSES.test(name),
    );
    if (classes.length === 0) {
      element.removeAttribute("class");
    } else {
      element.className = classes.join(" ");
    }
  }

  for (const input of fragment.querySelectorAll<HTMLInputElement>("input")) {
    if (input.type !== "checkbox" || !input.disabled) {
      input.remove();
      continue;
    }
    const marker = document.createElement("span");
    marker.className = "agentic-markdown__task-marker";
    marker.setAttribute("aria-hidden", "true");
    marker.textContent = input.checked ? "✓" : "";
    input.replaceWith(marker);
  }

  for (const link of fragment.querySelectorAll<HTMLAnchorElement>("a[href]")) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
}

function renderCodeHighlights(root: HTMLElement): void {
  for (const code of root.querySelectorAll<HTMLElement>("pre > code")) {
    if (
      code.classList.contains("language-mermaid") ||
      (code.textContent?.length ?? 0) > MAX_HIGHLIGHTED_CODE_CHARACTERS
    ) {
      continue;
    }
    const languageClass = [...code.classList].find((name) =>
      ALLOWED_CODE_LANGUAGE_CLASS.test(name),
    );
    const language = languageClass?.slice("language-".length);
    if (language === undefined || !hljs.getLanguage(language)) continue;
    hljs.highlightElement(code);
  }
}

function renderMath(root: HTMLElement): void {
  try {
    renderMathInElement(root, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "\\[", right: "\\]", display: true },
        { left: "\\(", right: "\\)", display: false },
        { left: "$", right: "$", display: false },
      ],
      errorCallback: () => undefined,
      maxExpand: 1_000,
      maxSize: 10,
      strict: "ignore",
      throwOnError: false,
      trust: false,
    });
  } catch {
    // The original sanitized text remains readable when a formula is invalid.
  }
}

function prepareMermaidDiagrams(root: HTMLElement): void {
  for (const code of root.querySelectorAll<HTMLElement>(
    "pre > code.language-mermaid",
  )) {
    const pre = code.parentElement;
    if (!(pre instanceof HTMLPreElement)) continue;
    const source = code.textContent ?? "";
    const figure = document.createElement("figure");
    figure.className = "agentic-mermaid";
    const canvas = document.createElement("div");
    canvas.className = "agentic-mermaid__canvas";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "Mermaid diagram");
    canvas.textContent = "Rendering diagram…";
    const details = document.createElement("details");
    details.className = "agentic-mermaid__source";
    const summary = document.createElement("summary");
    summary.textContent = "Diagram source";
    code.className = "language-mermaid";
    pre.replaceWith(figure);
    details.append(summary, pre);
    figure.append(canvas, details);
    scheduleMermaidRender(canvas, source);
  }
}

function scheduleMermaidRender(canvas: HTMLElement, source: string): void {
  mermaidRenderQueue = mermaidRenderQueue
    .then(async () => {
      if (!canvas.isConnected) return;
      if (!isAdmittedMermaidSource(source)) {
        throw new Error("Diagram source is outside the safe rendering contract.");
      }
      const mermaid = await loadMermaid();
      if (!canvas.isConnected) return;
      mermaidRenderSequence += 1;
      const result = await mermaid.render(
        `branespace-mermaid-${mermaidRenderSequence}`,
        source,
      );
      if (!canvas.isConnected) return;
      const svg = DOMPurify.sanitize(result.svg, {
        ALLOW_DATA_ATTR: false,
        FORBID_ATTR: ["href", "xlink:href"],
        FORBID_TAGS: ["a", "foreignObject", "image", "script"],
        RETURN_DOM_FRAGMENT: true,
        USE_PROFILES: { svg: true, svgFilters: true },
      });
      canvas.replaceChildren(svg);
    })
    .catch(() => {
      if (!canvas.isConnected) return;
      canvas.classList.add("agentic-mermaid__canvas--error");
      canvas.textContent = "This diagram could not be rendered safely.";
    });
}

function isAdmittedMermaidSource(source: string): boolean {
  return (
    source.length > 0 &&
    source.length <= MAX_MERMAID_CHARACTERS &&
    !/%%\s*\{/u.test(source) &&
    !/^\s*click\s+/imu.test(source) &&
    !/<\/?(?:script|style|iframe|object|embed|foreignObject)\b/iu.test(source)
  );
}

function loadMermaid(): Promise<typeof import("mermaid").default> {
  mermaidModulePromise ??= import("mermaid").then(({ default: mermaid }) => {
    mermaid.initialize({
      htmlLabels: false,
      maxEdges: 500,
      maxTextSize: MAX_MERMAID_CHARACTERS,
      secure: [
        "secure",
        "securityLevel",
        "startOnLoad",
        "maxEdges",
        "maxTextSize",
        "theme",
        "themeCSS",
        "themeVariables",
        "htmlLabels",
      ],
      securityLevel: "strict",
      startOnLoad: false,
      suppressErrorRendering: true,
      theme: "dark",
    });
    return mermaid;
  });
  return mermaidModulePromise;
}
