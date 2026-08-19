import type {
  Disposable,
  LocalUiCommand,
  LocalUiCommandContext,
  LocalUiCommandRegistrationApi,
} from "./contracts";

interface CommandRecord {
  readonly ownerModuleId: string;
  readonly command: LocalUiCommand;
}

export class LocalUiCommandRegistry {
  readonly #commands = new Map<string, CommandRecord>();

  registrationApi(moduleId: string): LocalUiCommandRegistrationApi {
    return {
      register: (command) => this.register(moduleId, command),
    };
  }

  async execute(
    commandId: string,
    context: LocalUiCommandContext,
    input: unknown,
  ): Promise<unknown> {
    const record = this.#commands.get(commandId);
    if (record === undefined) {
      throw new Error(`Local UI command ${commandId} is unavailable.`);
    }
    return record.command.execute(context, input);
  }

  list(): readonly { id: string; title: string; ownerModuleId: string }[] {
    return [...this.#commands.values()]
      .map((record) => ({
        id: record.command.id,
        title: record.command.title,
        ownerModuleId: record.ownerModuleId,
      }))
      .sort((left, right) => left.id.localeCompare(right.id));
  }

  private register(moduleId: string, command: LocalUiCommand): Disposable {
    if (this.#commands.has(command.id)) {
      throw new Error(`Local UI command ${command.id} already has an owner.`);
    }
    this.#commands.set(command.id, { ownerModuleId: moduleId, command });
    return {
      dispose: () => {
        const current = this.#commands.get(command.id);
        if (current?.command === command && current.ownerModuleId === moduleId) {
          this.#commands.delete(command.id);
        }
      },
    };
  }
}
