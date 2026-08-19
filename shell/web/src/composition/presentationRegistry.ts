import type {
  Disposable,
  PresentationContribution,
  PresentationContributionApi,
  PresentationDecoratorContribution,
  SemanticPresentation,
  SemanticPresentationInput,
} from "./contracts";

interface OwnedPrimary {
  readonly key: string;
  readonly moduleId: string;
  readonly contribution: PresentationContribution;
}

interface OwnedDecorator {
  readonly key: string;
  readonly moduleId: string;
  readonly contribution: PresentationDecoratorContribution;
}

export class PresentationRegistry {
  readonly #primaries = new Map<string, OwnedPrimary>();
  readonly #decorators = new Map<string, OwnedDecorator>();

  contributionApi(moduleId: string): PresentationContributionApi {
    return {
      register: (contribution) => this.register(moduleId, contribution),
      decorate: (contribution) => this.decorate(moduleId, contribution),
    };
  }

  resolve(input: SemanticPresentationInput): SemanticPresentation {
    const candidates = [...this.#primaries.values()]
      .filter(
        (record) =>
          record.contribution.context === input.context &&
          (record.contribution.type === input.type ||
            record.contribution.type === "*"),
      )
      .sort((left, right) => compareContributions(left, right, input.type));
    let presentation: SemanticPresentation | undefined;
    for (const candidate of candidates) {
      try {
        presentation = candidate.contribution.present(input);
        break;
      } catch {
        // A failed bundled presentation stays local and permits fallback.
      }
    }
    if (presentation === undefined) {
      presentation = { title: input.type };
    }

    const decorators = [...this.#decorators.values()]
      .filter(
        (record) =>
          record.contribution.context === input.context &&
          (record.contribution.type === input.type ||
            record.contribution.type === "*"),
      )
      .sort((left, right) => compareContributions(left, right, input.type));
    for (const decorator of decorators) {
      try {
        presentation = {
          ...presentation,
          ...decorator.contribution.decorate(input, presentation),
        };
      } catch {
        // Decorators are optional and cannot suppress the primary.
      }
    }
    return presentation;
  }

  snapshot(): {
    primaries: readonly { moduleId: string; id: string }[];
    decorators: readonly { moduleId: string; id: string }[];
  } {
    return {
      primaries: [...this.#primaries.values()]
        .map((record) => ({
          moduleId: record.moduleId,
          id: record.contribution.id,
        }))
        .sort(compareIdentity),
      decorators: [...this.#decorators.values()]
        .map((record) => ({
          moduleId: record.moduleId,
          id: record.contribution.id,
        }))
        .sort(compareIdentity),
    };
  }

  private register(
    moduleId: string,
    contribution: PresentationContribution,
  ): Disposable {
    const key = `${moduleId}\0${contribution.id}`;
    if (this.#primaries.has(key)) {
      throw new Error(
        `Duplicate presentation contribution ${moduleId}/${contribution.id}.`,
      );
    }
    const record = { key, moduleId, contribution };
    this.#primaries.set(key, record);
    return registration(this.#primaries, record);
  }

  private decorate(
    moduleId: string,
    contribution: PresentationDecoratorContribution,
  ): Disposable {
    const key = `${moduleId}\0${contribution.id}`;
    if (this.#decorators.has(key)) {
      throw new Error(
        `Duplicate presentation decorator ${moduleId}/${contribution.id}.`,
      );
    }
    const record = { key, moduleId, contribution };
    this.#decorators.set(key, record);
    return registration(this.#decorators, record);
  }
}

function compareContributions(
  left: OwnedPrimary | OwnedDecorator,
  right: OwnedPrimary | OwnedDecorator,
  exactType: string,
): number {
  const leftExact = left.contribution.type === exactType ? 1 : 0;
  const rightExact = right.contribution.type === exactType ? 1 : 0;
  return (
    rightExact - leftExact ||
    (right.contribution.priority ?? 0) -
      (left.contribution.priority ?? 0) ||
    left.moduleId.localeCompare(right.moduleId) ||
    left.contribution.id.localeCompare(right.contribution.id)
  );
}

function compareIdentity(
  left: { moduleId: string; id: string },
  right: { moduleId: string; id: string },
): number {
  return (
    left.moduleId.localeCompare(right.moduleId) ||
    left.id.localeCompare(right.id)
  );
}

function registration<T extends { key: string }>(
  map: Map<string, T>,
  record: T,
): Disposable {
  return {
    dispose: () => {
      if (map.get(record.key) === record) {
        map.delete(record.key);
      }
    },
  };
}
