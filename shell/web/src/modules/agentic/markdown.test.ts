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
});
