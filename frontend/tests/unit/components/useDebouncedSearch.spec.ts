import { effectScope } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useDebouncedSearch } from "../../../src/components/useDebouncedSearch";

describe("useDebouncedSearch", () => {
  afterEach(() => vi.useRealTimers());

  it("submits trimmed input immediately", () => {
    const search = vi.fn();
    const scope = effectScope();
    const debounce = scope.run(() => useDebouncedSearch(search))!;

    debounce.submit("  portal  ");

    expect(search).toHaveBeenCalledWith("portal");
    scope.stop();
  });

  it("debounces non-empty input and cancels pending work", () => {
    vi.useFakeTimers();
    const search = vi.fn();
    const scope = effectScope();
    const debounce = scope.run(() => useDebouncedSearch(search))!;

    debounce.schedule("first");
    debounce.schedule("second");
    vi.advanceTimersByTime(250);
    expect(search).toHaveBeenCalledOnce();
    expect(search).toHaveBeenCalledWith("second");

    debounce.schedule("third");
    scope.stop();
    vi.runAllTimers();
    expect(search).toHaveBeenCalledOnce();
  });

  it("clears the search without waiting", () => {
    vi.useFakeTimers();
    const search = vi.fn();
    const scope = effectScope();
    const debounce = scope.run(() => useDebouncedSearch(search))!;

    debounce.schedule("   ");

    expect(search).toHaveBeenCalledWith("");
    scope.stop();
  });
});
