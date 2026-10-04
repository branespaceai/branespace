import { afterEach, describe, expect, test } from "vitest";

import { renderRichMarkdown } from "./markdown";

describe("Agentic rich Markdown projection", () => {
  afterEach(() => {
    document.body.replaceChildren();
  });

  test("renders GFM, highlighted code, and KaTeX while removing active markup", () => {
    const rendered = renderRichMarkdown(`
## Bounded response

- [x] durable
- [ ] inspectable

| State | Owner |
| --- | --- |
| running | Core |

Inline math: $E = mc^2$

\`\`\`typescript
const owner: string = "Core";
\`\`\`

[Safe link](https://example.com/reference)

<script>globalThis.compromised = true</script>
<img src="https://tracker.example/pixel" onerror="globalThis.compromised = true">
<a href="javascript:alert(1)" onclick="alert(1)">unsafe link</a>
<div class="attacker" style="position:fixed">plain container</div>
`);

    document.body.append(rendered);

    expect(rendered.querySelector("h2")?.textContent).toBe("Bounded response");
    expect(rendered.querySelectorAll(".agentic-markdown__task-marker")).toHaveLength(2);
    expect(rendered.querySelector("table")?.textContent).toContain("running");
    expect(rendered.querySelector("pre code.hljs")?.textContent).toContain(
      'const owner: string = "Core";',
    );
    expect(rendered.querySelector(".katex")?.textContent).toContain("E");
    expect(rendered.querySelector("script, img, iframe, style")).toBeNull();
    expect(rendered.querySelector(".attacker")).toBeNull();

    const safeLink = rendered.querySelector<HTMLAnchorElement>(
      'a[href="https://example.com/reference"]',
    );
    expect(safeLink?.target).toBe("_blank");
    expect(safeLink?.rel).toBe("noopener noreferrer");
    const unsafeLink = Array.from(rendered.querySelectorAll("a")).find(
      (link) => link.textContent === "unsafe link",
    );
    expect(unsafeLink?.hasAttribute("href")).toBe(false);
    expect(unsafeLink?.hasAttribute("onclick")).toBe(false);
  });

  test("projects Mermaid source into a bounded lazy-render figure", () => {
    const rendered = renderRichMarkdown(`
\`\`\`mermaid
flowchart LR
  A[Core] --> B[Shell projection]
\`\`\`
`);

    expect(rendered.querySelector(".agentic-mermaid__canvas")?.textContent).toBe(
      "Rendering diagram…",
    );
    expect(rendered.querySelector("details summary")?.textContent).toBe(
      "Diagram source",
    );
    expect(rendered.querySelector("code.language-mermaid")?.textContent).toContain(
      "A[Core] --> B[Shell projection]",
    );
  });

  test.each([
    [String.raw`\(x=5\)`, false],
    ["$x=5$", false],
    ["$`x=5`$", false],
    [String.raw`\[x=5\]`, true],
    ["$$x=5$$", true],
    ["$$\nx=5\n$$", true],
    ["\\[\nx=5\n\\]", true],
    ["```math\nx=5\n```", true],
  ])("preserves TeX and display mode for %s", (source, display) => {
    const rendered = renderRichMarkdown(source);
    expect(rendered.querySelectorAll(".katex")).toHaveLength(1);
    expect(rendered.querySelector("annotation")?.textContent?.trim()).toBe("x=5");
    expect(rendered.querySelector(".katex-display") !== null).toBe(display);
    expect(rendered.querySelector("math")).not.toBeNull();
  });

  test("preserves matrix rows, visible set braces, and Markdown-sensitive TeX", () => {
    const matrix = String.raw`\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}`;
    const set = String.raw`\{1,2\}`;
    const rendered = renderRichMarkdown(`$$\n${matrix}\n$$\n\n$${set}$`);
    expect([...rendered.querySelectorAll("annotation")].map((node) => node.textContent?.trim()))
      .toEqual([matrix, set]);
    expect(rendered.querySelectorAll("mtr")).toHaveLength(2);
    expect(rendered.querySelector(".katex-display br")).toBeNull();
  });

  test("preserves line wrapping and TeX comments inside explicit inline delimiters", () => {
    const tex = "x % a comment\n+ y";
    const rendered = renderRichMarkdown(`Before \\(${tex}\\) after.`);
    expect(rendered.querySelector("annotation")?.textContent).toBe(tex);
    expect(rendered.querySelector(".katex-display")).toBeNull();
  });

  test("preserves wrapped inline math in a list without consuming the next item", () => {
    const rendered = renderRichMarkdown("- Before \\(x\n  + y\\) after.\n- Next item.");
    expect(rendered.querySelector("annotation")?.textContent).toBe("x\n+ y");
    expect(rendered.querySelectorAll("li")).toHaveLength(2);
    expect(rendered.querySelectorAll("li")[1].textContent).toBe("Next item.");
  });

  test("keeps ordinary Markdown blocks and fenced examples intact around math", () => {
    const rendered = renderRichMarkdown("Before \\(x\\).\n\n" +
      "```typescript\nconst sample = '$x$';\n```\n\n" +
      "## After\n\n- **bold**\n- `literal`\n\n" +
      "| Code | Value |\n| --- | --- |\n| `a\\|b` | $5 |\n");
    expect(rendered.querySelectorAll(".katex")).toHaveLength(1);
    expect(rendered.querySelector("h2")?.textContent).toBe("After");
    expect(rendered.querySelector("pre code")?.textContent).toContain("const sample = '$x$';");
    expect(rendered.querySelectorAll("li")).toHaveLength(2);
    expect(rendered.querySelector("td code")?.textContent).toBe("a|b");
    expect(rendered.querySelectorAll("td")[1].textContent).toBe("$5");
  });

  test("preserves formulas in table cells, lists, quotes and emphasis", () => {
    const rendered = renderRichMarkdown(String.raw`
| Formula | Meaning |
| --- | --- |
| $|x|$ | absolute value |
| $\|v\|$ | norm |

- **Result: \(x_1*x_2\)**

> \[
> \boxed{x=5}
> \]
`);
    expect([...rendered.querySelectorAll("annotation")].map((node) => node.textContent?.trim()))
      .toEqual(["|x|", String.raw`\|v\|`, "x_1*x_2", String.raw`\boxed{x=5}`]);
    expect(rendered.querySelectorAll("tbody td")).toHaveLength(4);
    expect(rendered.querySelector("li strong .katex")).not.toBeNull();
    expect(rendered.querySelector("blockquote .katex-display")).not.toBeNull();
  });

  test.each([
    "It costs $5 and $10.",
    String.raw`It costs \$5 and \$10.`,
    "`$x=5$` and `\\(x=5\\)`",
    "```latex\n\\frac{1}{2}\n```",
    "```math\nx=5",
    "(x - 1)^x = 2^10",
    String.raw`<code>\(x=5\)</code>`,
  ])("leaves currency and literal source out of math rendering: %s", (source) => {
    expect(renderRichMarkdown(source).querySelector(".katex")).toBeNull();
  });

  test("preserves failed expressions exactly and still renders their neighbors", () => {
    const invalid = String.raw`\[\frac{1}{\]`;
    const unknown = String.raw`$\notARealCommand{x}$`;
    const unfinished = String.raw`\(x_1`;
    const rendered = renderRichMarkdown(`${invalid}\n\n${unknown}\n\n${unfinished}\n\n$y=2$`);
    expect(rendered.textContent).toContain(invalid);
    expect(rendered.textContent).toContain(unknown);
    expect(rendered.textContent).toContain(unfinished);
    expect([...rendered.querySelectorAll("annotation")].map((node) => node.textContent)).toEqual(["y=2"]);
  });

  test("renders the reported answer through ordinary Markdown", () => {
    const rendered = renderRichMarkdown(String.raw`A neat solution is **\(x=5\)**, since
\[
(5-1)^5=4^5=(2^2)^5=2^{10}.
\]

For \(1<x\le2\), the left side is at most \(1\).

\[
\boxed{x=5}
\]`);
    expect(rendered.querySelectorAll(".katex")).toHaveLength(5);
    expect(rendered.querySelectorAll(".katex-display")).toHaveLength(2);
    expect(rendered.querySelector("strong annotation")?.textContent).toBe("x=5");
    expect(rendered.querySelector(".agentic-math-source")).toBeNull();
  });

  test.each(["equation", "equation*", "align", "align*", "alignat", "alignat*", "gather", "gather*"])(
    "renders a standalone %s environment without dropping its structure", (environment) => {
      const body = environment.startsWith("alignat") ? "{1}x &= 5" : "x=5";
      const source = `\\begin{${environment}}\n${body}\n\\end{${environment}}`;
      const rendered = renderRichMarkdown(source);
      expect(rendered.querySelector(".katex-display annotation")?.textContent).toBe(source);
    },
  );

  test.each([
    ["$5 and $10, then $x=5$", ["x=5"]],
    [String.raw`\$5 and \$10; \(x=5\)`, ["x=5"]],
    ["$5–$10, $x$", ["x"]],
    ["$ x $ and $2$", ["2"]],
    ["$x$$y$", ["x", "y"]],
    [String.raw`\\(literal\\) and \(x\)`, ["x"]],
    [String.raw`**before \(a*b\) after** and ~~$c_d$~~`, ["a*b", "c_d"]],
    [String.raw`[\(x=5\)](https://example.com/$path$ "\(title\)")`, ["x=5"]],
    [String.raw`https://example.com/$path$ and <span title="$attribute$">$x$</span>`, ["x"]],
  ])("respects literal and Markdown boundaries in %s", (source, tex) => {
    const rendered = renderRichMarkdown(source);
    expect([...rendered.querySelectorAll("annotation")].map((node) => node.textContent)).toEqual(tex);
  });

  test("keeps escaped code pipes and mathematical pipes distinct inside a table", () => {
    const rendered = renderRichMarkdown("| Math | Code | Text |\n| --- | --- | --- |\n" +
      String.raw`| $\|v\|$ | ` + "`a\\|b` | c\\|d |\n");
    expect(rendered.querySelector("annotation")?.textContent).toBe(String.raw`\|v\|`);
    expect(rendered.querySelector("td code")?.textContent).toBe("a|b");
    expect([...rendered.querySelectorAll("td")].at(-1)?.textContent).toBe("c|d");
  });

  test("preserves mathematical link labels inside tables", () => {
    const rendered = renderRichMarkdown(String.raw`| Link | Value |
| --- | --- |
| [$\|v\|$](https://example.com) | $x$ |`);
    expect(rendered.querySelector("td a annotation")?.textContent).toBe(String.raw`\|v\|`);
    expect(rendered.querySelectorAll("td")).toHaveLength(2);
  });

  test.each([
    String.raw`\href{javascript:alert(1)}{x}`,
    String.raw`\href{https://example.com}{x}`,
    String.raw`\includegraphics{https://example.com/pixel}`,
    String.raw`\htmlClass{attacker}{x}`,
    String.raw`\htmlStyle{position:fixed}{x}`,
    String.raw`\def\loop{\loop}\loop`,
  ])("falls back to inert source for unsafe or unbounded commands: %s", (tex) => {
    const source = `\\[${tex}\\]`;
    const rendered = renderRichMarkdown(`${source}\n\n$y$`);
    expect(rendered.querySelector(".agentic-math-source")?.textContent).toBe(source);
    expect(rendered.querySelectorAll("annotation")).toHaveLength(1);
    expect(rendered.querySelector("script, img, iframe, a, .attacker")).toBeNull();
  });

  test("isolates response macros and discards definitions made by rejected formulas", () => {
    const source = String.raw`$\gdef\answer{5}\answer$ then $\answer$`;
    expect(renderRichMarkdown(source).querySelectorAll(".katex")).toHaveLength(2);
    expect(renderRichMarkdown(String.raw`$\answer$`).querySelector(".katex")).toBeNull();
    const failed = renderRichMarkdown(String.raw`$\gdef\answer{5}\badCommand$ then $\answer$`);
    expect(failed.querySelector(".katex")).toBeNull();
    expect(failed.querySelectorAll(".agentic-math-source")).toHaveLength(2);
  });

  test("limits formula size and count while keeping exact source readable", () => {
    const oversized = `$$${"x".repeat(16_385)}$$`;
    const rendered = renderRichMarkdown(`${oversized}\n\n${Array.from({ length: 129 }, () => "$x$").join(" ")}`);
    expect(rendered.querySelectorAll(".katex")).toHaveLength(128);
    expect(rendered.querySelectorAll(".agentic-math-source")).toHaveLength(2);
    expect(rendered.querySelector(".agentic-math-source")?.textContent).toBe(oversized);
    const largeMessage = "a".repeat(262_145);
    expect(renderRichMarkdown(largeMessage).textContent).toBe(largeMessage);
  });

  test("bounds aggregate TeX work and repeated scans of unclosed delimiters", () => {
    const formula = `$$x${" ".repeat(16_000)}$$`;
    const rendered = renderRichMarkdown(Array.from({ length: 5 }, () => formula).join("\n\n"));
    expect(rendered.querySelectorAll(".katex")).toHaveLength(4);
    expect(rendered.querySelector(".agentic-math-source")?.textContent).toBe(formula);

    const unfinished = "\\[\n\n".repeat(2_000);
    const bounded = renderRichMarkdown(unfinished);
    expect(bounded.classList.contains("agentic-markdown--plain")).toBe(true);
    expect(bounded.textContent).toBe(unfinished);
  });

  test("never treats model HTML or entity-encoded delimiters as host math tokens", () => {
    const rendered = renderRichMarkdown(String.raw`<span title="brane-math-forged-0">$x$</span>
<span class="katex" data-math="x" onclick="alert(1)">literal</span>
&#36;y&#36;

$\text{<img src=x onerror=alert(1)>}$`);
    expect(rendered.querySelectorAll("annotation")).toHaveLength(2);
    expect(rendered.querySelector("script, img, [onclick], [data-math]")).toBeNull();
    expect(rendered.textContent).toContain("$y$");
    expect(rendered.querySelector(".katex")?.closest("[title]")?.getAttribute("title")).toBe("brane-math-forged-0");
  });
});
