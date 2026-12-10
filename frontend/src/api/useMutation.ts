import { shallowRef } from "vue";
import { failureMessage } from "./client";

/** Manages serialized mutation execution with pending, error, and notice state. */
export function useMutation(handleError?: (error: unknown) => boolean) {
  const pending = shallowRef(false);
  const error = shallowRef("");
  const notice = shallowRef("");

  /** Runs one mutation, invokes its success callback, and normalizes unhandled failures. */
  async function run<T>(
    perform: () => Promise<T>,
    onSuccess?: (value: T) => void | Promise<void>,
    message?: string,
  ) {
    if (pending.value) return;
    pending.value = true;
    error.value = "";
    notice.value = "";
    try {
      const result = await perform();
      await onSuccess?.(result);
      if (message) notice.value = message;
    } catch (reason) {
      if (!handleError?.(reason)) error.value = failureMessage(reason);
    } finally {
      pending.value = false;
    }
  }

  return { pending, error, notice, run };
}
