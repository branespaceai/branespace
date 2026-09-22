import type { FunctionToolReadRequests } from "../../../contracts/functionTools/functionToolRuns";
import {
  canonicalJsonV1Bytes,
  type CanonicalJsonValue,
} from "../../../presenter/canonicalJson";

/** User input only. Core materializes and reviews the complete requests before consent. */
export class FunctionToolReadRequestControls {
  readonly root = document.createElement("fieldset");
  readonly #message = document.createElement("p");
  #fields: {
    bindingId: string;
    arguments: HTMLTextAreaElement;
    count: HTMLInputElement;
  }[] = [];
  constructor(readonly changed: () => void) {
    this.root.className = "agentic-function-profile__reads";
    this.root.hidden = true;
    const legend = document.createElement("legend");
    legend.textContent = "Reads to approve for this Run";
    this.#message.setAttribute("role", "status");
    this.root.append(legend, this.#message);
    this.root.addEventListener("input", () => {
      this.#message.textContent = this.value === undefined
        ? "Enter an array of argument objects for each read and a whole-number call limit. The combined limit is 32."
        : "The initial review will show these exact requests, destinations, and call limits.";
      this.changed();
    });
  }
  update(tools: readonly {
    bindingId: string;
    publicName: string;
  }[]): void {
    if (JSON.stringify(tools.map(tool => tool.bindingId)) ===
        JSON.stringify(this.#fields.map(field => field.bindingId))) return;
    for (const child of [...this.root.querySelectorAll("label")]) child.remove();
    this.#fields = tools.map(tool => {
      const argumentsInput = document.createElement("textarea");
      argumentsInput.className = "br-input";
      argumentsInput.rows = 3;
      argumentsInput.maxLength = 131_072;
      argumentsInput.placeholder = '[{"document_id":"…"}]';
      const requestLabel = document.createElement("label");
      requestLabel.textContent = `${tool.publicName}: exact read arguments (JSON array)`;
      requestLabel.append(argumentsInput);
      const count = document.createElement("input");
      count.className = "br-input";
      count.type = "number";
      count.min = "1";
      count.max = "32";
      count.step = "1";
      count.value = "1";
      const countLabel = document.createElement("label");
      countLabel.textContent = `${tool.publicName}: maximum calls`;
      countLabel.append(count);
      this.root.append(requestLabel, countLabel);
      return {
        bindingId: tool.bindingId,
        arguments: argumentsInput,
        count
      };
    });
    this.root.hidden = tools.length === 0;
    this.#message.textContent = "Enter exact read arguments. The initial review will show the complete requests and destinations.";
  }
  get value(): readonly FunctionToolReadRequests[] | undefined {
    try {
      const entries = this.#fields.map(field => {
        const args: unknown = JSON.parse(field.arguments.value);
        const count = field.count.valueAsNumber;
        if (!Array.isArray(args) || args.length < 1 || args.length > 32 ||
            !args.every(item => item !== null && typeof item === "object" && !Array.isArray(item)) ||
            !Number.isInteger(count) || count < 1 || count > 32) throw new Error();
        return {
          bindingId: field.bindingId,
          maximumCallCount: count,
          arguments: args as Record<string, unknown>[]
        };
      });
      if (entries.reduce((sum, entry) => sum + entry.arguments.length, 0) > 32 ||
          entries.reduce((sum, entry) => sum + entry.maximumCallCount, 0) > 32 ||
          canonicalJsonV1Bytes(entries as CanonicalJsonValue).byteLength > 131_072) return undefined;
      return entries;
    } catch {
      return undefined;
    }
  }
}
