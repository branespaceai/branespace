import katex, { type KatexOptions } from "katex";
import { Tokenizer, type MarkedExtension, type Token, type Tokens } from "marked";

const MAX_FORMULA_CHARACTERS = 16_384;
const MAX_FORMULAS = 128;
const MAX_TOTAL_MATH_CHARACTERS = 65_536;
const MAX_SCAN_WORK = 2_097_152;
type ScanBudget = { remaining: number };
const DELIMITERS = [
  { left: "$$", right: "$$", display: true },
  { left: "$`", right: "`$", display: false },
  { left: "\\[", right: "\\]", display: true },
  { left: "\\(", right: "\\)", display: false },
  { left: "$", right: "$", display: false },
] as const;
const DISPLAY_ENVIRONMENT = /^\\begin\{(equation\*?|align\*?|alignat\*?|gather\*?)\}/u;

interface MathToken extends Tokens.Generic {
  type: "braneMath";
  raw: string;
  tex: string;
  display: boolean;
  closed: boolean;
}

/** One projection owns its tokens, slot identities, budgets and macro scope. */
export function createMathProjection(): {
  extension: MarkedExtension;
  render: (root: HTMLElement) => void;
} {
  const prefix = `brane-math-${crypto.randomUUID()}-`;
  const slots = new Map<string, MathToken>();
  const budget: ScanBudget = { remaining: MAX_SCAN_WORK };
  const macros: NonNullable<KatexOptions["macros"]> = Object.create(null);

  function slot(token: MathToken): string {
    const key = `${prefix}${slots.size}`;
    slots.set(key, token);
    // The source is escaped before Markdown sanitization. The unpredictable,
    // per-render identity is never accepted from input or persisted as authority.
    return `<span title="${key}">${escapeHtml(token.raw)}</span>`;
  }

  return {
    extension: {
      extensions: [
        {
          name: "braneMath",
          level: "block",
          start(source) {
            return /(?:^|\n) {0,3}(?:\$\$|\\\[|\\begin\{(?:equation|align|alignat|gather)\*?\})/u.exec(source)?.index;
          },
          tokenizer(source) {
            const indent = /^ {0,3}/u.exec(source)![0];
            const token = readMath(source.slice(indent.length), budget);
            if (!token?.display) return;
            return { ...token, raw: indent + token.raw };
          },
          renderer(token) { return slot(token as MathToken); },
        },
        {
          name: "braneMath",
          level: "inline",
          start(source) { return source.search(/\$|\\[([]/u); },
          tokenizer(source) {
            if (this.lexer.state.inRawBlock) return;
            return readMath(source, budget);
          },
          renderer(token) { return slot(token as MathToken); },
        },
      ],
      tokenizer: {
        // Inline extensions alone cannot protect math from an enclosing emphasis
        // token or GFM's earlier table-cell split. Both must see opaque math.
        emStrong(source, masked, previous) {
          if (source[0] !== "*" && source[0] !== "_") return false;
          return Tokenizer.prototype.emStrong.call(this, source, maskMath(source, masked, this, budget), previous);
        },
        del(source, masked, previous) {
          if (source[0] !== "~") return false;
          return Tokenizer.prototype.del.call(this, source, maskMath(source, masked, this, budget), previous);
        },
        table(source) { return mathTable(source, this, budget); },
        paragraph(source) { return mathProse(source, this, budget, "paragraph"); },
        text(source) { return mathProse(source, this, budget, "text"); },
      },
      renderer: {
        code(token) {
          if (token.lang !== "math") return false;
          const opening = /^ {0,3}(`{3,}|~{3,})math[ \t]*\n/u.exec(token.raw);
          const lastLine = token.raw.trimEnd().split("\n").at(-1) ?? "";
          const closing = /^ {0,3}(`{3,}|~{3,})[ \t]*$/u.exec(lastLine);
          if (!opening || !closing || closing[1][0] !== opening[1][0] || closing[1].length < opening[1].length) {
            return false;
          }
          return slot({ type: "braneMath", raw: token.raw, tex: token.text, display: true, closed: true });
        },
      },
    },
    render(root) {
      let attempts = 0;
      let characters = 0;
      for (const node of root.querySelectorAll<HTMLSpanElement>("span[title]")) {
        const token = slots.get(node.title);
        if (!token || node.childElementCount !== 0 || node.textContent !== token.raw) continue;
        slots.delete(node.title);
        node.removeAttribute("title");
        const admitted = token.closed && token.tex.length <= MAX_FORMULA_CHARACTERS &&
          attempts < MAX_FORMULAS && characters + token.tex.length <= MAX_TOTAL_MATH_CHARACTERS;
        if (admitted) {
          attempts += 1;
          characters += token.tex.length;
          const candidate = document.createElement("span");
          const candidateMacros = { ...macros };
          let deniedCommand = false;
          try {
            katex.render(token.tex, candidate, {
              displayMode: token.display,
              output: "htmlAndMathml",
              macros: candidateMacros,
              maxExpand: 1_000,
              maxSize: 10,
              strict: "ignore",
              throwOnError: true,
              // Deny every trust-requiring command, and fall back to source
              // rather than presenting KaTeX's partial red-command rendering.
              trust: () => { deniedCommand = true; return false; },
            });
            if (!deniedCommand) {
              Object.assign(macros, candidateMacros);
              node.replaceChildren(...candidate.childNodes);
              continue;
            }
          } catch {
            // Invalid/unsupported math affects only this expression. Failed
            // macro definitions are not committed to subsequent expressions.
          }
        }
        node.className = token.display ? "agentic-math-source agentic-math-source--display" : "agentic-math-source";
        node.title = admitted ? "This formula could not be rendered." : "Formula shown as source.";
      }
      slots.clear();
    },
  };
}

function readMath(source: string, budget: ScanBudget): MathToken | undefined {
  const environment = DISPLAY_ENVIRONMENT.exec(source);
  const delimiter = environment
    ? { left: environment[0], right: `\\end{${environment[1]}}`, display: true }
    : DELIMITERS.find(({ left }) => source.startsWith(left));
  if (!delimiter) return;
  const { left, right, display } = delimiter;
  if (left === "$" && (!source[1] || /\s/u.test(source[1]))) return;

  let end = -1;
  for (let index = left.length; index < source.length; index += 1) {
    spendScanWork(budget);
    if (source.startsWith(right, index)) { end = index; break; }
    if ((left === "$" || left === "$`") && source[index] === "\n") break;
    if (source[index] === "\\") index += 1;
  }
  if (left === "$" && (end < 0 || /\s/u.test(source[end - 1]) || /[0-9]/u.test(source[end + 1] ?? ""))) return;
  if (end >= 0) {
    const raw = source.slice(0, end + right.length);
    return { type: "braneMath", raw, tex: environment ? raw : source.slice(left.length, end), display, closed: true };
  }
  // Explicit incomplete delimiters retain their spelling. Do not invent the
  // closing delimiter or consume later paragraphs looking for a substitute.
  const boundary = source.search(/\n[ \t]*\n/u);
  const raw = source.slice(0, boundary < 0 ? source.length : boundary);
  return { type: "braneMath", raw, tex: raw.slice(left.length), display, closed: false };
}

/** Walk prose while respecting the same code/link/tag boundaries as Marked. */
function scanInline(
  source: string,
  tokenizer: Tokenizer,
  budget: ScanBudget,
  math: (start: number, end: number) => void,
  pipe: (index: number) => void = () => undefined,
): void {
  for (let index = 0; index < source.length;) {
    spendScanWork(budget);
    const tail = source.slice(index);
    const token = readMath(tail, budget);
    if (token) {
      math(index, index + token.raw.length);
      index += token.raw.length;
      continue;
    }
    if (source[index] === "\\") { index += 2; continue; }
    let protectedRaw: string | undefined;
    if (source[index] === "`") protectedRaw = tokenizer.codespan(tail)?.raw;
    if (source[index] === "<") {
      protectedRaw = tokenizer.rules.inline.tag.exec(tail)?.[0] ?? tokenizer.autolink(tail)?.raw;
      const tag = /^<(code|pre|kbd|script|style|textarea)(?:\s|>)/iu.exec(protectedRaw ?? "");
      if (tag) {
        const closing = new RegExp(`</${tag[1]}\\s*>`, "iu").exec(tail);
        protectedRaw = closing ? tail.slice(0, closing.index + closing[0].length) : tail;
      }
    }
    if (source[index] === "[" || tail.startsWith("![")) {
      const state = { ...tokenizer.lexer.state };
      const link = tokenizer.link(tail) ?? tokenizer.reflink(tail, tokenizer.lexer.tokens.links);
      protectedRaw = link?.raw;
      Object.assign(tokenizer.lexer.state, state);
      if (link && "tokens" in link && link.tokens && containsMath(link.tokens)) {
        math(index, index + link.raw.length);
      }
    }
    if (/^(?:https?:\/\/|www\.)/iu.test(tail)) protectedRaw = tokenizer.url(tail)?.raw;
    if (protectedRaw) { index += protectedRaw.length; continue; }
    if (source[index] === "|") pipe(index);
    index += 1;
  }
}

function containsMath(tokens: readonly Token[]): boolean {
  return tokens.some((token) => token.type === "braneMath" ||
    ("tokens" in token && Array.isArray(token.tokens) && containsMath(token.tokens)));
}

function mathProse<T extends "paragraph" | "text">(
  source: string,
  tokenizer: Tokenizer,
  budget: ScanBudget,
  type: T,
): { type: T; raw: string; text: string; tokens: Token[] } | false | undefined {
  if (!source.includes("\n") || !/\$|\\[([]/u.test(source)) return false;
  // A wrapped inline equation may start a continuation line with '+', '-' or
  // another Markdown block marker. Hide only its line breaks during block
  // admission, then queue the ORIGINAL text for inline parsing and rendering.
  const pieces: string[] = [];
  let previous = 0;
  scanInline(source, tokenizer, budget, (start, end) => {
    pieces.push(source.slice(previous, start), source.slice(start, end).replace(/\n/gu, " "));
    previous = end;
  });
  if (previous === 0) return false;
  const masked = pieces.join("") + source.slice(previous);
  if (masked === source) return false;
  const match = tokenizer.rules.block[type].exec(masked);
  if (!match) return;
  const raw = source.slice(0, match[0].length);
  const text = type === "paragraph" ? raw.replace(/\n$/u, "") : raw;
  return { type, raw, text, tokens: tokenizer.lexer.inline(text) };
}

function maskMath(source: string, masked: string, tokenizer: Tokenizer, budget: ScanBudget): string {
  const offset = masked.length - source.length;
  const pieces: string[] = [];
  let previous = 0;
  scanInline(source, tokenizer, budget, (start, end) => {
    pieces.push(masked.slice(offset + previous, offset + start), "a".repeat(end - start));
    previous = end;
  });
  if (previous === 0) return masked;
  return masked.slice(0, offset) + pieces.join("") + masked.slice(offset + previous);
}

function splitMathCells(row: string, tokenizer: Tokenizer, budget: ScanBudget): string[] {
  const cells: string[] = [];
  let previous = 0;
  scanInline(row, tokenizer, budget, () => undefined, (index) => {
    cells.push(row.slice(previous, index).trim());
    previous = index + 1;
  });
  cells.push(row.slice(previous).trim());
  if (cells[0] === "") cells.shift();
  if (cells.at(-1) === "") cells.pop();
  return cells.map((source) => {
    const pieces: string[] = [];
    let previous = 0;
    scanInline(source, tokenizer, budget, (start, end) => {
      pieces.push(source.slice(previous, start).replace(/\\\|/gu, "|"), source.slice(start, end));
      previous = end;
    });
    pieces.push(source.slice(previous).replace(/\\\|/gu, "|"));
    return pieces.join("");
  });
}

function mathTable(source: string, tokenizer: Tokenizer, budget: ScanBudget): Tokens.Table | false | undefined {
  // Retain Marked's block admission and alignment grammar; only cell splitting
  // changes. Keep the raw source, including escaped pipes inside TeX, intact.
  const match = tokenizer.rules.block.table.exec(source);
  if (!match || !tokenizer.rules.other.tableDelimiter.test(match[2])) return;
  let containsMath = false;
  scanInline(match[0], tokenizer, budget, () => { containsMath = true; });
  if (!containsMath) return false;
  const header = splitMathCells(match[1], tokenizer, budget);
  const alignments = match[2].replace(tokenizer.rules.other.tableAlignChars, "").split("|");
  if (header.length !== alignments.length) return;
  const align = alignments.map((cell): Tokens.TableCell["align"] =>
    tokenizer.rules.other.tableAlignRight.test(cell) ? "right" :
      tokenizer.rules.other.tableAlignCenter.test(cell) ? "center" :
        tokenizer.rules.other.tableAlignLeft.test(cell) ? "left" : null);
  const cell = (text: string, index: number, isHeader: boolean): Tokens.TableCell => ({
    text, tokens: tokenizer.lexer.inline(text), header: isHeader, align: align[index],
  });
  const rows = match[3]?.trim() ? match[3].replace(tokenizer.rules.other.tableRowBlankLine, "").split("\n") : [];
  return {
    type: "table", raw: match[0].replace(/\n+$/u, ""), align,
    header: header.map((text, index) => cell(text, index, true)),
    rows: rows.map((row) => {
      const values = splitMathCells(row, tokenizer, budget);
      return header.map((_, index) => cell(values[index] ?? "", index, false));
    }),
  };
}

function escapeHtml(source: string): string {
  return source.replace(/[&<>"']/gu, (character) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]!);
}

function spendScanWork(budget: ScanBudget): void {
  // Count repeated scans too, not only input size. The Markdown caller catches
  // exhaustion and projects the complete original response as plain text.
  if (--budget.remaining < 0) throw new Error("Math parsing work limit exceeded.");
}
