import { flushPromises } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import { useMutation } from "../../../src/api/useMutation";

describe("useMutation", () => {
  it("publishes successful results and optional notices", async () => {
    const mutation = useMutation();
    const success = vi.fn();

    const task = mutation.run(async () => 42, success, "Saved");
    expect(mutation.pending.value).toBe(true);
    await task;

    expect(success).toHaveBeenCalledWith(42);
    expect(mutation.notice.value).toBe("Saved");
    expect(mutation.error.value).toBe("");
    expect(mutation.pending.value).toBe(false);
  });

  it("blocks concurrent runs and reports unhandled failures", async () => {
    let release!: () => void;
    const first = new Promise<void>((resolve) => { release = resolve; });
    const mutation = useMutation();
    const ignored = vi.fn();

    const pending = mutation.run(() => first);
    await mutation.run(ignored);
    expect(ignored).not.toHaveBeenCalled();
    release();
    await pending;

    await mutation.run(async () => { throw new Error("boom"); });
    expect(mutation.error.value).toContain("could not be completed");
  });

  it("lets a custom handler consume failures", async () => {
    const handler = vi.fn().mockReturnValue(true);
    const mutation = useMutation(handler);

    await mutation.run(async () => { throw new Error("handled"); });
    await flushPromises();

    expect(handler).toHaveBeenCalledOnce();
    expect(mutation.error.value).toBe("");
  });
});
