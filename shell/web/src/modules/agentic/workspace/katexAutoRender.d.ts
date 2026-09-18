declare module "katex/contrib/auto-render" {
  import type { KatexOptions } from "katex";

  interface AutoRenderDelimiter {
    readonly left: string;
    readonly right: string;
    readonly display: boolean;
  }

  interface AutoRenderOptions extends KatexOptions {
    readonly delimiters?: readonly AutoRenderDelimiter[];
    readonly errorCallback?: (message: string, error: Error) => void;
    readonly ignoredClasses?: readonly string[];
    readonly ignoredTags?: readonly string[];
    readonly preProcess?: (math: string) => string;
  }

  export default function renderMathInElement(
    element: HTMLElement,
    options?: AutoRenderOptions,
  ): void;
}
