import {
  For,
  Show,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";

import { ApiClientError } from "../../bridge/transport/apiClient";
import type {
  MemoryManagerItem,
  MemoryManagerPage,
  MemoryManagerViewOperations,
  MemoryUnresolvedForgetRequest,
} from "../../contracts/memory/memoryManager";
import { UiAlert, UiLoadingIndicator } from "../../host/ui/UiPrimitives";

const PAGE_LIMIT = 50;
const QUERY_DEADLINE_MS = 8_000;

interface MemoryManagerViewProps {
  readonly operations: MemoryManagerViewOperations;
  readonly abortSignal: AbortSignal;
}

interface Feedback {
  readonly severity: "error" | "success" | "warning";
  readonly title: string;
  readonly message: string;
}

type ForgetTarget = MemoryManagerItem | MemoryUnresolvedForgetRequest;

export function MemoryManagerView(props: MemoryManagerViewProps) {
  const [page, setPage] = createSignal<MemoryManagerPage>();
  const [cursorTrail, setCursorTrail] = createSignal<
    readonly (string | undefined)[]
  >([undefined]);
  const [searchDraft, setSearchDraft] = createSignal("");
  const [activeSearch, setActiveSearch] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [queryError, setQueryError] = createSignal<string>();
  const [feedback, setFeedback] = createSignal<Feedback>();
  const [unresolvedForgets, setUnresolvedForgets] = createSignal<
    readonly MemoryUnresolvedForgetRequest[]
  >([]);
  const [forgetting, setForgetting] = createSignal(false);
  let querySequence = 0;
  let queryController: AbortController | undefined;

  const hasPreviousPage = createMemo(() => cursorTrail().length > 1);

  onMount(() => {
    refreshUnresolvedForgets();
    void loadPage([undefined], undefined);
  });
  onCleanup(() => {
    querySequence += 1;
    queryController?.abort();
  });

  async function loadPage(
    targetTrail = cursorTrail(),
    targetSearch = activeSearch(),
  ): Promise<boolean> {
    const sequence = querySequence + 1;
    querySequence = sequence;
    queryController?.abort();
    const request = boundedRequest(props.abortSignal, QUERY_DEADLINE_MS);
    queryController = request.controller;
    setLoading(true);
    setQueryError(undefined);
    try {
      const next = await props.operations.queryMemoryItems({
        limit: PAGE_LIMIT,
        ...(targetSearch === undefined ? {} : { search: targetSearch }),
        ...(targetTrail.at(-1) === undefined
          ? {}
          : { cursor: targetTrail.at(-1) }),
        signal: request.controller.signal,
      });
      if (sequence !== querySequence || props.abortSignal.aborted) return false;
      setPage(next);
      setCursorTrail(targetTrail);
      setActiveSearch(targetSearch);
      return true;
    } catch (error) {
      if (sequence === querySequence && !props.abortSignal.aborted) {
        setQueryError(memoryQueryError(error));
      }
      return false;
    } finally {
      request.dispose();
      if (queryController === request.controller) {
        queryController = undefined;
      }
      if (sequence === querySequence) setLoading(false);
    }
  }

  async function submitSearch(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (loading()) return;
    const exactSearch = searchDraft();
    setFeedback(undefined);
    await loadPage(
      [undefined],
      exactSearch.length === 0 ? undefined : exactSearch,
    );
  }

  function refreshUnresolvedForgets(): void {
    setUnresolvedForgets(props.operations.listUnresolvedForgetRequests());
  }

  async function requestForget(item: ForgetTarget): Promise<void> {
    if (forgetting()) return;
    setFeedback(undefined);
    setForgetting(true);
    const expectedRevision =
      "revision" in item ? item.revision : item.expectedRevision;
    const options = {
      memoryId: item.memoryId,
      memoryScopeId: item.memoryScopeId,
      expectedRevision,
      text: item.text,
      signal: props.abortSignal,
    };
    try {
      const result = await props.operations.requestForgetMemoryItem(options);
      if (props.abortSignal.aborted || result === undefined) return;
      refreshUnresolvedForgets();
      if ("kind" in result) {
        setFeedback({
          severity: "warning",
          title: "Resolve pending forget requests first",
          message:
            "The bounded unresolved-action ledger is full. Use a Retry / reconcile control in Uncertain forget requests below before starting another forget.",
        });
        return;
      }
      if (result.outcome === "forgotten" || result.outcome === "already_forgotten") {
        setPage((current) => removeItemFromPage(current, item));
        setFeedback({
          severity: "success",
          title: "Removed from active recall",
          message:
            "The memory will no longer participate in active recall. Private historical records may remain for integrity and recovery.",
        });
      } else if (result.outcome === "not_found") {
        setPage((current) => removeItemFromPage(current, item));
        setFeedback({
          severity: "warning",
          title: "Memory no longer available",
          message: "The selected memory is no longer present in active Memory state.",
        });
      } else if (result.outcome === "revision_conflict") {
        setFeedback({
          severity: "warning",
          title: "Memory changed",
          message:
            "Memory has a newer revision. The list was refreshed; review the current text before making another decision.",
        });
      } else {
        setFeedback({
          severity: "warning",
          title: "Memory is being reindexed",
          message:
            "Forgetting is temporarily unavailable while Memory changes vector generations. Try again after reindexing finishes.",
        });
      }
      await loadPage();
    } catch {
      if (props.abortSignal.aborted) return;
      refreshUnresolvedForgets();
      await loadPage();
      if (!props.abortSignal.aborted) {
        setFeedback({
          severity: "warning",
          title: "Forget outcome is uncertain",
          message:
            "Core could not prove whether the request took effect. The current list was refreshed and Branespace did not retry automatically. Review it before retrying the same request.",
        });
      }
    } finally {
      refreshUnresolvedForgets();
      if (!props.abortSignal.aborted) setForgetting(false);
    }
  }

  return (
    <section class="memory-manager" aria-label="Memory manager contents">
      <header class="memory-manager__intro">
        <div>
          <p class="memory-manager__eyebrow">Private local Memory</p>
          <p>
            Inspect retained propositions and remove individual memories from
            active recall.
          </p>
        </div>
        <button
          class="ui-action memory-manager__refresh"
          type="button"
          disabled={loading() || forgetting()}
          onClick={() => void loadPage()}
        >
          Refresh
        </button>
      </header>

      <form class="memory-manager__search" role="search" onSubmit={submitSearch}>
        <label for="memory-manager-search">Search memories</label>
        <div>
          <input
            id="memory-manager-search"
            type="search"
            autocomplete="off"
            value={searchDraft()}
            onInput={(event) => setSearchDraft(event.currentTarget.value)}
          />
          <button class="ui-action ui-action--primary" type="submit" disabled={loading()}>
            Search
          </button>
        </div>
      </form>

      <Show when={feedback()}>
        {(notice) => (
          <UiAlert
            severity={notice().severity}
            title={notice().title}
            onDismiss={() => setFeedback(undefined)}
          >
            {notice().message}
          </UiAlert>
        )}
      </Show>

      <Show when={queryError()}>
        {(message) => (
          <UiAlert
            severity="error"
            title="Memory list unavailable"
            actions={
              <button type="button" onClick={() => void loadPage()}>
                Try again
              </button>
            }
          >
            {message()}
          </UiAlert>
        )}
      </Show>

      <Show when={unresolvedForgets().length > 0}>
        <section
          class="memory-manager__unresolved"
          aria-labelledby="memory-manager-unresolved-title"
        >
          <header>
            <h3 id="memory-manager-unresolved-title">
              Uncertain forget requests
            </h3>
            <p>
              These effects may already have completed. Reconcile them with
              their original hidden request identity; Branespace will not retry
              automatically.
            </p>
          </header>
          <ul>
            <For each={unresolvedForgets()}>
              {(item) => (
                <li>
                  <div>
                    <p class="memory-manager__unresolved-text">{item.text}</p>
                    <p class="memory-manager__unresolved-meta">
                      Scope <code>{item.memoryScopeId}</code> · revision{" "}
                      {item.expectedRevision}
                    </p>
                  </div>
                  <button
                    class="ui-action"
                    type="button"
                    disabled={forgetting()}
                    aria-label={`Retry or reconcile uncertain forget for memory ${item.memoryId}`}
                    onClick={() => void requestForget(item)}
                  >
                    Retry / reconcile
                  </button>
                </li>
              )}
            </For>
          </ul>
        </section>
      </Show>

      <Show when={loading() && page() === undefined}>
        <UiLoadingIndicator
          class="memory-manager__loading"
          label="Loading retained memories…"
          variant="linear"
        />
      </Show>

      <Show when={page()}>
        {(current) => (
          <>
            <Show
              when={current().items.length > 0}
              fallback={
                <div class="memory-manager__empty">
                  <h3>No retained memories found</h3>
                  <p>
                    {activeSearch() === undefined
                      ? "Memory has no active propositions to manage."
                      : "No active propositions match this search."}
                  </p>
                </div>
              }
            >
              <div
                class="memory-manager__table-wrap"
                tabindex="0"
                aria-label="Retained memories table"
                aria-busy={loading()}
              >
                <table class="memory-manager__table">
                  <caption>
                    {activeSearch() === undefined
                      ? "Retained memories"
                      : `Retained memories matching “${activeSearch()}”`}
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Memory</th>
                      <th scope="col">Collection</th>
                      <th scope="col">Revision</th>
                      <th scope="col">Retained</th>
                      <th scope="col"><span class="memory-manager__visually-hidden">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    <For each={current().items}>
                      {(item) => (
                        <tr>
                          <td class="memory-manager__text">{item.text}</td>
                          <td><code>{item.memoryScopeId}</code></td>
                          <td>{item.revision}</td>
                          <td>{item.retainedSequence}</td>
                          <td>
                            <button
                              class="ui-action memory-manager__forget"
                              type="button"
                              disabled={forgetting()}
                              aria-label={`Forget memory ${item.memoryId} from active recall`}
                              onClick={() => void requestForget(item)}
                            >
                              Forget
                            </button>
                          </td>
                        </tr>
                      )}
                    </For>
                  </tbody>
                </table>
              </div>
            </Show>

            <footer class="memory-manager__pagination" aria-label="Memory pages">
              <span>{current().items.length} memories on this page</span>
              <div>
                <button
                  class="ui-action"
                  type="button"
                  disabled={!hasPreviousPage() || loading()}
                  onClick={() =>
                    void loadPage(cursorTrail().slice(0, -1), activeSearch())
                  }
                >
                  Previous
                </button>
                <button
                  class="ui-action"
                  type="button"
                  disabled={current().nextCursor === undefined || loading()}
                  onClick={() => {
                    const nextCursor = current().nextCursor;
                    if (nextCursor !== undefined) {
                      void loadPage(
                        [...cursorTrail(), nextCursor],
                        activeSearch(),
                      );
                    }
                  }}
                >
                  Next
                </button>
              </div>
            </footer>
          </>
        )}
      </Show>
    </section>
  );
}

function boundedRequest(parent: AbortSignal, deadlineMs: number) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (parent.aborted) controller.abort();
  else parent.addEventListener("abort", abort, { once: true });
  const timeout = window.setTimeout(() => controller.abort(), deadlineMs);
  return {
    controller,
    dispose() {
      window.clearTimeout(timeout);
      parent.removeEventListener("abort", abort);
    },
  };
}

function memoryQueryError(error: unknown): string {
  if (error instanceof ApiClientError && error.status === 401) {
    return "Trusted Shell authority is unavailable. Open Branespace from a fresh trusted launch URL.";
  }
  if (error instanceof ApiClientError && error.kind === "aborted") {
    return "The Memory query did not finish within its bounded time.";
  }
  if (error instanceof TypeError) {
    return "Memory returned an invalid bounded projection.";
  }
  return "Core could not load the private Memory projection.";
}

function removeItemFromPage(
  page: MemoryManagerPage | undefined,
  item: Pick<MemoryManagerItem, "memoryId" | "memoryScopeId">,
): MemoryManagerPage | undefined {
  if (page === undefined) return undefined;
  return {
    ...page,
    items: page.items.filter(
      (candidate) =>
        candidate.memoryId !== item.memoryId ||
        candidate.memoryScopeId !== item.memoryScopeId,
    ),
  };
}
