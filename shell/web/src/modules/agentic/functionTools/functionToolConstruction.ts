/** Explicit per-turn response filters. Core resolves and reviews every recipient. */
export class FunctionToolConstructionControls {
  readonly root = document.createElement("fieldset");
  readonly #enabled = document.createElement("input");
  readonly #providers = document.createElement("textarea");
  readonly #details = document.createElement("div");
  readonly #error = document.createElement("p");

  constructor(changed: () => void) {
    this.root.className = "agentic-function-read-requests";
    const legend = document.createElement("legend");
    legend.textContent = "Response filters";
    const toggle = document.createElement("label");
    this.#enabled.type = "checkbox";
    this.#enabled.className = "br-native-choice";
    this.#providers.className = "br-input";
    toggle.append(this.#enabled, " Filter this response before saving it to the conversation");
    const label = document.createElement("label");
    label.textContent = "Filter providers, in execution order";
    this.#providers.rows = 3;
    this.#providers.maxLength = 8192;
    this.#providers.setAttribute("aria-label", label.textContent);
    this.#providers.placeholder = "One installed response-filter provider ID per line";
    label.append(this.#providers);
    const explanation = document.createElement("p");
    explanation.textContent = "Core will review the exact filters before the Run. Filters receive the final response after model and Memory processing. The filtered response text is saved to this conversation; generated artifacts are unchanged. If a filter fails, the response is withheld.";
    this.#error.setAttribute("role", "status");
    this.#details.append(label, explanation, this.#error);
    this.#details.hidden = true;
    this.root.append(legend, toggle, this.#details);
    this.#enabled.addEventListener("change", () => {
      this.#details.hidden = !this.#enabled.checked;
      changed();
    });
    this.#providers.addEventListener("input", () => {
      this.#error.textContent = this.value === undefined
        ? "Enter at most 32 provider IDs, one per line, without spaces." : "";
      changed();
    });
  }

  get value(): readonly string[] | null | undefined {
    if (!this.#enabled.checked) return null;
    const providers = this.#providers.value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
    if (providers.length > 32 || providers.some((item) => !/^[A-Za-z0-9_.:-]{1,255}$/.test(item))) return undefined;
    return providers;
  }

  clear(): void {
    this.#enabled.checked = false;
    this.#providers.value = this.#error.textContent = "";
    this.#details.hidden = true;
  }
}
