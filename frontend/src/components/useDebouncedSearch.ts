import { onScopeDispose } from "vue";

const SEARCH_DELAY_MS = 250;

/** Creates cancellable debounced search controls for a query callback. */
export function useDebouncedSearch(search: (query: string) => void) {
  let timer: number | undefined;

  /** Cancels the pending debounced search callback. */
  function cancel() {
    window.clearTimeout(timer);
    timer = undefined;
  }

  /** Submits a trimmed query immediately after cancelling any pending callback. */
  function submit(query: string) {
    cancel();
    search(query.trim());
  }

  /** Schedules a non-empty query or clears the search immediately. */
  function schedule(query: string) {
    cancel();
    if (!query.trim()) {
      search("");
      return;
    }
    timer = window.setTimeout(() => submit(query), SEARCH_DELAY_MS);
  }

  onScopeDispose(cancel);
  return { schedule, submit, cancel };
}
