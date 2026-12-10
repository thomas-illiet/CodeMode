import { describe, expect, it, vi } from "vitest";

const app = vi.hoisted(() => ({
  mount: vi.fn(),
  use: vi.fn(),
  createApp: vi.fn(),
  router: { name: "router" },
}));
app.use.mockReturnValue({ mount: app.mount });
app.createApp.mockReturnValue({ use: app.use });

vi.mock("vue", async (importOriginal) => ({
  ...await importOriginal<typeof import("vue")>(),
  createApp: app.createApp,
}));
vi.mock("../../src/router", () => ({ router: app.router }));

describe("frontend bootstrap", () => {
  it("installs the router and mounts the root application", async () => {
    await import("../../src/main");
    expect(app.createApp).toHaveBeenCalledOnce();
    expect(app.use).toHaveBeenCalledWith(app.router);
    expect(app.mount).toHaveBeenCalledWith("#app");
  });
});
