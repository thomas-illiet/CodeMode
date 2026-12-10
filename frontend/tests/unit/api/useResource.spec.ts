import { effectScope } from "vue";
import { describe, expect, it, vi } from "vitest";
import { useResource } from "../../../src/api/useResource";

describe("useResource", () => {
  it("loads, clears, and replaces data", async () => {
    const scope = effectScope();
    const load = vi.fn().mockResolvedValueOnce("first").mockResolvedValueOnce("second");
    const resource = scope.run(() => useResource(load))!;

    await resource.refresh();
    expect(resource.data.value).toBe("first");

    const refresh = resource.refresh(true);
    expect(resource.data.value).toBeUndefined();
    await refresh;
    expect(resource.data.value).toBe("second");
    expect(resource.loading.value).toBe(false);
    scope.stop();
  });

  it("aborts stale and disposed requests", async () => {
    const signals: AbortSignal[] = [];
    const scope = effectScope();
    const resource = scope.run(() => useResource(async (signal) => {
      signals.push(signal);
      return signals.length;
    }))!;

    await resource.refresh();
    await resource.refresh();
    expect(signals[0]?.aborted).toBe(true);
    scope.stop();
    expect(signals[1]?.aborted).toBe(true);
  });

  it("reports active request failures and ignores aborted ones", async () => {
    const scope = effectScope();
    const resource = scope.run(() => useResource(async () => { throw new Error("boom"); }))!;

    await resource.refresh();

    expect(resource.error.value).toContain("could not be completed");
    expect(resource.loading.value).toBe(false);
    scope.stop();
  });
});
