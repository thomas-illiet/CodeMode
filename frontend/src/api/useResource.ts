import { onScopeDispose, shallowRef } from "vue";
import { failureMessage } from "./client";

/** Manages abortable asynchronous resource data, loading, and error state. */
export function useResource<T>(load: (signal: AbortSignal) => Promise<T>) {
  const data = shallowRef<T>();
  const error = shallowRef("");
  const loading = shallowRef(false);
  let active: AbortController | undefined;

  /** Aborts the prior request, reloads the resource, and optionally clears stale data. */
  async function refresh(clear = false) {
    active?.abort();
    const request = new AbortController();
    active = request;
    if (clear) data.value = undefined;
    loading.value = true;
    error.value = "";
    try {
      const result = await load(request.signal);
      if (!request.signal.aborted) data.value = result;
    } catch (reason) {
      if (!request.signal.aborted) error.value = failureMessage(reason);
    } finally {
      if (active === request) loading.value = false;
    }
  }

  onScopeDispose(() => active?.abort());
  return { data, error, loading, refresh };
}
