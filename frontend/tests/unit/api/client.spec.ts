import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => {
  const methods = {
    GET: vi.fn(),
    POST: vi.fn(),
    PUT: vi.fn(),
    PATCH: vi.fn(),
    DELETE: vi.fn(),
  };
  return { methods, middleware: undefined as undefined | Record<string, (context: never) => unknown> };
});

vi.mock("openapi-fetch", () => ({
  default: vi.fn(() => ({
    ...mocks.methods,
    use(middleware: Record<string, (context: never) => unknown>) {
      mocks.middleware = middleware;
    },
  })),
}));

import {
  adminApi,
  catalogEndpointErrorField,
  connectionsApi,
  failureMessage,
  isCatalogAccessResetRequired,
  privateConnectorsApi,
  serviceAccountsApi,
  sessionApi,
  sessionExpired,
  setCsrfToken,
  tokensApi,
  usageApi,
} from "../../../src/api/client";

function result(status = 200, data: unknown = { ok: true }, error?: unknown) {
  return Promise.resolve({ response: new Response(null, { status }), data, error });
}

describe("API client", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    for (const method of Object.values(mocks.methods)) method.mockImplementation(() => result());
    setCsrfToken(null);
  });

  it("adds CSRF headers only to state-changing requests", () => {
    const request = new Request("https://portal.example/api/v1/connections", { method: "POST" });
    setCsrfToken("csrf-token");
    const changed = mocks.middleware?.onRequest?.({ request } as never) as Request;
    expect(changed.headers.get("X-CSRF-Token")).toBe("csrf-token");

    const safe = new Request("https://portal.example/api/v1/session", { method: "GET" });
    mocks.middleware?.onRequest?.({ request: safe } as never);
    expect(safe.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("announces expired sessions except failed login attempts", () => {
    const expired = vi.fn();
    sessionExpired.addEventListener("expired", expired);
    const request = new Request("https://portal.example/api/v1/connections");
    const response = new Response(null, { status: 401 });
    expect(mocks.middleware?.onResponse?.({ request, response } as never)).toBe(response);
    expect(expired).toHaveBeenCalledOnce();

    const login = new Request("https://portal.example/api/v1/session", { method: "POST" });
    mocks.middleware?.onResponse?.({ request: login, response } as never);
    expect(expired).toHaveBeenCalledOnce();
    sessionExpired.removeEventListener("expired", expired);
  });

  it("maps response failures to safe messages and catalog fields", async () => {
    mocks.methods.GET.mockReturnValueOnce(result(422, undefined, { code: "endpoint_profile_required" }));
    const profileError = await tokensApi.list().catch((error: unknown) => error);
    expect(failureMessage(profileError)).toBe("Check the form fields and try again.");
    expect(catalogEndpointErrorField(profileError)).toBe("profile");

    mocks.methods.GET.mockReturnValueOnce(result(422, undefined, { code: "invalid_mcp_endpoint", detail: "Invalid endpoint" }));
    const endpointError = await tokensApi.list().catch((error: unknown) => error);
    expect(failureMessage(endpointError)).toBe("Invalid endpoint");
    expect(catalogEndpointErrorField(endpointError)).toBe("endpoint");

    mocks.methods.GET.mockReturnValueOnce(result(409, undefined, { code: "catalog_access_reset_required", detail: "Reset" }));
    const resetError = await tokensApi.list().catch((error: unknown) => error);
    expect(isCatalogAccessResetRequired(resetError)).toBe(true);
    expect(catalogEndpointErrorField(resetError)).toBeUndefined();
    expect(isCatalogAccessResetRequired(new Error("other"))).toBe(false);
    expect(failureMessage(new Error("other"))).toContain("Check your connection");
  });

  it("handles authentication, server, mutation, and empty-response errors", async () => {
    mocks.methods.POST.mockReturnValueOnce(result(401, undefined));
    await expect(sessionApi.login("user", "wrong")).rejects.toThrow("login or password");

    mocks.methods.GET.mockReturnValueOnce(result(401, undefined));
    await expect(sessionApi.get()).rejects.toThrow("session has ended");

    mocks.methods.GET.mockReturnValueOnce(result(500, undefined));
    await expect(sessionApi.get()).rejects.toThrow("could not complete");

    mocks.methods.GET.mockReturnValueOnce(Promise.resolve({ response: new Response(null, { status: 200 }) }));
    await expect(sessionApi.get()).rejects.toThrow("empty response");

    mocks.methods.DELETE.mockReturnValueOnce(result(403, undefined, { detail: "Forbidden action" }));
    await expect(sessionApi.logout()).rejects.toThrow("Forbidden action");
  });

  it("delegates every typed endpoint to openapi-fetch", async () => {
    await sessionApi.get();
    await sessionApi.login("login", "password");
    await sessionApi.logout();
    await connectionsApi.list({});
    await connectionsApi.save("id", "token");
    await connectionsApi.saveCredentials("id", {});
    await connectionsApi.setEnabled("id", true);
    await connectionsApi.remove("id");
    await connectionsApi.test("id");
    await connectionsApi.tools("id", "query", 2, "excluded");
    await tokensApi.list();
    await tokensApi.create("label");
    await tokensApi.revoke("token");
    await privateConnectorsApi.get("private");
    await privateConnectorsApi.create({} as never);
    await privateConnectorsApi.update("private", {} as never);
    await privateConnectorsApi.delete("private", 3);
    await privateConnectorsApi.test("private");
    await adminApi.users("query", 1);
    await adminApi.setRole("user", "admin");
    await adminApi.deleteUser("user");
    await adminApi.userUsage("user", 30);
    await adminApi.catalog();
    await adminApi.userCatalog();
    await adminApi.userConnector("connector");
    await adminApi.updateUserConnector("connector", {} as never);
    await adminApi.probeConnector("connector");
    await adminApi.connectorUsers("connector", "query", 1);
    await adminApi.createDraft({} as never);
    await adminApi.updateDraft("connector", {} as never);
    await adminApi.deleteConnector("connector", 4);
    await serviceAccountsApi.list("query", 1);
    await serviceAccountsApi.create("login", "Display");
    await serviceAccountsApi.update("account", "Renamed");
    await serviceAccountsApi.delete("account");
    await serviceAccountsApi.rotatePassword("account");
    await serviceAccountsApi.setSuspended("account", true);
    await serviceAccountsApi.usage("account", 7);
    await usageApi.get("self", 90);

    expect(mocks.methods.GET).toHaveBeenCalled();
    expect(mocks.methods.POST).toHaveBeenCalled();
    expect(mocks.methods.PUT).toHaveBeenCalled();
    expect(mocks.methods.PATCH).toHaveBeenCalled();
    expect(mocks.methods.DELETE).toHaveBeenCalled();
  });
});
