export type MaybePromise<T> = T | Promise<T>;

export interface Disposable {
  dispose(): MaybePromise<void>;
}

export type FrontendModuleTrust = "bundled-trusted";

export type FrontendViewPlacement = "workspace" | "system.module";

export interface FrontendViewDescriptor {
  readonly id: string;
  readonly title: string;
  readonly description: string;
  readonly category?: string;
  readonly hostId: string;
  /**
   * Host-owned placement lane. Existing workspace views omit this field and
   * retain their original workspace behavior; system managers must opt into
   * the exact `system.module` lane.
   */
  readonly placement?: FrontendViewPlacement;
}

export interface FrontendModuleDescriptor {
  readonly id: string;
  readonly title: string;
  readonly version: string;
  readonly apiVersion: 1;
  readonly trust: FrontendModuleTrust;
  readonly backendPluginDependencies: readonly string[];
  readonly views: readonly FrontendViewDescriptor[];
}

export interface ResolvedFrontendViewDescriptor extends FrontendViewDescriptor {
  readonly moduleId: string;
  readonly moduleTitle: string;
}

export interface FrontendViewInstance {
  readonly id: string;
  readonly moduleId: string;
  readonly contributionId: string;
  readonly hostId: string;
  readonly createdAt: number;
  title: string;
  state: unknown;
}

export interface FrontendModuleContext {
  readonly moduleId: string;
  readonly abortSignal: AbortSignal;
  readonly extensions: ExtensionContributionApi;
  readonly presentations: PresentationContributionApi;
  readonly uiCommands: LocalUiCommandRegistrationApi;
}

export interface FrontendViewContext {
  readonly view: FrontendViewInstance;
  readonly abortSignal: AbortSignal;
  readonly extensions: ExtensionOutletApi;
  setTitle(title: string): void;
}

export interface FrontendContributionModule {
  readonly apiVersion: 1;
  activate(context: FrontendModuleContext): MaybePromise<FrontendModuleRuntime>;
}

export interface FrontendModuleRuntime extends Disposable {
  createView(
    contributionId: string,
    context: FrontendViewContext,
  ): MaybePromise<FrontendViewController>;
}

export interface FrontendViewController extends Disposable {
  readonly kind: "dom";
  mount(
    container: HTMLElement,
    context: FrontendViewContext,
  ): MaybePromise<Disposable | void>;
  activate?(): MaybePromise<void>;
  deactivate?(): MaybePromise<void>;
}

export interface MountedViewHost extends Disposable {
  activate(): MaybePromise<void>;
  deactivate(): MaybePromise<void>;
}

export interface FrontendViewHost {
  readonly id: string;
  mount(request: {
    readonly container: HTMLElement;
    readonly controller: FrontendViewController;
    readonly context: FrontendViewContext;
  }): Promise<MountedViewHost>;
}

export interface ExtensionMountContext<TSnapshot> {
  readonly moduleId: string;
  readonly viewId: string;
  readonly outletInstanceId: string;
  readonly abortSignal: AbortSignal;
  getSnapshot(): TSnapshot;
}

export interface ExtensionContribution<TSnapshot = unknown> {
  readonly id: string;
  readonly target: string;
  readonly priority?: number;
  mount(
    container: HTMLElement,
    context: ExtensionMountContext<TSnapshot>,
  ): MaybePromise<Disposable | void>;
}

export interface ExtensionOutletDescriptor<TSnapshot = unknown> {
  readonly target: string;
  readonly instanceId: string;
  readonly container: HTMLElement;
  readonly cardinality: "one" | "many";
  getSnapshot(): TSnapshot;
}

export interface ExtensionContributionApi {
  contribute<TSnapshot>(
    contribution: ExtensionContribution<TSnapshot>,
  ): Disposable;
}

export interface ExtensionOutletApi {
  createOutlet<TSnapshot>(
    descriptor: ExtensionOutletDescriptor<TSnapshot>,
  ): Disposable;
}

export interface SemanticPresentationInput {
  readonly type: string;
  readonly context: string;
  readonly value: Readonly<Record<string, unknown>>;
}

export interface SemanticPresentation {
  readonly title: string;
  readonly subtitle?: string;
  readonly icon?: string;
  readonly badges?: readonly string[];
}

export interface PresentationContribution {
  readonly id: string;
  readonly type: string | "*";
  readonly context: string;
  readonly priority?: number;
  present(input: SemanticPresentationInput): SemanticPresentation;
}

export interface PresentationDecoratorContribution {
  readonly id: string;
  readonly type: string | "*";
  readonly context: string;
  readonly priority?: number;
  decorate(
    input: SemanticPresentationInput,
    presentation: SemanticPresentation,
  ): Partial<SemanticPresentation>;
}

export interface PresentationContributionApi {
  register(contribution: PresentationContribution): Disposable;
  decorate(contribution: PresentationDecoratorContribution): Disposable;
}

export interface LocalUiCommandContext {
  readonly sourceModuleId: string;
  readonly sourceViewId?: string;
}

export interface LocalUiCommand {
  readonly id: string;
  readonly title: string;
  execute(context: LocalUiCommandContext, input: unknown): MaybePromise<unknown>;
}

export interface LocalUiCommandRegistrationApi {
  register(command: LocalUiCommand): Disposable;
}

export type FrontendModuleLoader = () => Promise<FrontendContributionModule>;

export type FrontendModuleLoadState =
  | "unloaded"
  | "loading"
  | "loaded"
  | "failed"
  | "disposing";

export interface FrontendModuleSnapshot {
  readonly moduleId: string;
  readonly state: FrontendModuleLoadState;
  readonly error?: string;
}

export type FrontendViewState =
  | "created"
  | "loading"
  | "mounted"
  | "failed"
  | "closing";

export interface FrontendViewSnapshot {
  readonly instance: FrontendViewInstance;
  readonly state: FrontendViewState;
  readonly active: boolean;
  readonly error?: string;
}
