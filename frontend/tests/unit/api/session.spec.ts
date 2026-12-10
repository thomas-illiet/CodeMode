import { mount } from "@vue/test-utils";
import { defineComponent, h } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  setCsrfToken: vi.fn(),
  sessionExpired: new EventTarget(),
}));

vi.mock("../../../src/api/client", () => ({
  sessionApi: { get: api.get, login: api.login, logout: api.logout },
  sessionExpired: api.sessionExpired,
  setCsrfToken: api.setCsrfToken,
  failureMessage: () => "Request failed",
}));

import { provideSession, useSession } from "../../../src/api/session";

const user = { id: "user", display_name: "Portal User", role: "user" };

function mountSession() {
  let provided!: ReturnType<typeof provideSession>;
  let consumed!: ReturnType<typeof useSession>;
  const Consumer = defineComponent({
    setup() {
      consumed = useSession();
      return () => h("span", consumed.user.value?.display_name ?? "guest");
    },
  });
  const wrapper = mount(defineComponent({
    setup() {
      provided = provideSession();
      return () => h(Consumer);
    },
  }));
  return { wrapper, provided, consumed };
}

describe("portal session", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({
      user,
      csrf_token: "csrf",
      login_url: "/auth/login",
      service_account_login_enabled: true,
    });
    api.login.mockResolvedValue({
      user,
      csrf_token: "new-csrf",
      login_url: "/auth/login",
      service_account_login_enabled: false,
    });
    api.logout.mockResolvedValue(undefined);
  });

  it("provides, refreshes, and consumes session state", async () => {
    const { wrapper, provided, consumed } = mountSession();
    expect(consumed.user).toBe(provided.user);

    await provided.refresh();

    expect(provided.user.value).toEqual(user);
    expect(provided.loginUrl.value).toBe("/auth/login");
    expect(provided.serviceAccountLoginEnabled.value).toBe(true);
    expect(api.setCsrfToken).toHaveBeenCalledWith("csrf");
    expect(wrapper.text()).toContain("Portal User");
    wrapper.unmount();
  });

  it("logs in, logs out, and clears local credentials", async () => {
    const { wrapper, provided } = mountSession();

    await provided.login("login", "password");
    expect(api.login).toHaveBeenCalledWith("login", "password");
    expect(provided.user.value).toEqual(user);

    await provided.logout();
    expect(api.logout).toHaveBeenCalledOnce();
    expect(provided.user.value).toBeNull();
    expect(api.setCsrfToken).toHaveBeenLastCalledWith(null);
    wrapper.unmount();
  });

  it("keeps the safe local login URL when the server returns another path", async () => {
    api.get.mockResolvedValueOnce({
      user: null,
      csrf_token: null,
      login_url: "https://unexpected.example/login",
    });
    const { wrapper, provided } = mountSession();

    await provided.refresh();

    expect(provided.loginUrl.value).toBe("/auth/login");
    expect(provided.serviceAccountLoginEnabled.value).toBe(false);
    wrapper.unmount();
  });

  it("rejects use outside the provider tree", () => {
    expect(() => mount(defineComponent({
      setup() {
        useSession();
        return () => h("div");
      },
    }))).toThrow("Missing portal session");
  });
});
