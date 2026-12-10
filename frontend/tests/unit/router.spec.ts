import { describe, expect, it } from "vitest";
import { router } from "../../src/router";

describe("router", () => {
  it("resolves every public route and lazy component", async () => {
    expect(router.resolve({ name: "home" }).path).toBe("/");
    expect(router.resolve({ name: "tools", params: { connectorId: "jira" } }).path).toContain("jira");
    expect(router.resolve("/missing").name).toBe("not-found");
    expect(router.resolve({ name: "admin" }).meta.admin).toBe(true);

    const lazy = router.getRoutes()
      .map((route) => route.components?.default)
      .filter((component): component is () => Promise<unknown> => typeof component === "function");
    await Promise.all(lazy.map((component) => component()));
  });

  it("preserves same-page positions and resets changed pages", () => {
    const scroll = router.options.scrollBehavior!;
    const current = router.resolve("/connexions");
    const other = router.resolve("/usage");
    expect(scroll(current, current, { left: 1, top: 2 })).toEqual({ left: 1, top: 2 });
    expect(scroll(current, current, null)).toBe(false);
    expect(scroll(other, current, null)).toEqual({ top: 0 });
  });
});
