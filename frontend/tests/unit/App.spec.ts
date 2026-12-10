import { flushPromises, shallowMount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { nextTick, shallowRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const sessionModule = vi.hoisted(() => ({
  provideSession: vi.fn(),
  useSession: vi.fn(),
}));

vi.mock("../../src/api/session", () => ({
  provideSession: sessionModule.provideSession,
  useSession: sessionModule.useSession,
}));

import App from "../../src/App.vue";
import PortalNavigation from "../../src/components/PortalNavigation.vue";

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "home", component: { template: "<div />" } },
      { path: "/connections", name: "connections", component: { template: "<div>Connections</div>" } },
      { path: "/admin", name: "admin", component: { template: "<div>Admin</div>" }, meta: { admin: true } },
    ],
  });
}

function sessionState() {
  return {
    user: shallowRef<null | { id: string; role: "user" | "admin" }>(null),
    loading: shallowRef(false),
    error: shallowRef(""),
    refresh: vi.fn().mockResolvedValue(undefined),
    logout: vi.fn().mockResolvedValue(undefined),
    clear: vi.fn(),
    sessionExpired: new EventTarget(),
  };
}

describe("App", () => {
  beforeEach(() => vi.clearAllMocks());

  it("loads signed-out sessions and clears expired sessions", async () => {
    const state = sessionState();
    sessionModule.provideSession.mockReturnValue(state);
    sessionModule.useSession.mockReturnValue({
      loginUrl: shallowRef("/auth/login"),
      serviceAccountLoginEnabled: shallowRef(false),
    });
    const router = makeRouter();
    await router.push({ name: "home" });
    await router.isReady();
    const wrapper = shallowMount(App, { global: { plugins: [router] } });
    expect(state.refresh).toHaveBeenCalledOnce();
    expect(wrapper.findComponent({ name: "SignIn" }).exists()).toBe(true);

    state.sessionExpired.dispatchEvent(new Event("expired"));
    expect(state.clear).toHaveBeenCalledOnce();
    wrapper.unmount();
    state.sessionExpired.dispatchEvent(new Event("expired"));
    expect(state.clear).toHaveBeenCalledOnce();
  });

  it("renders loading and retry states", async () => {
    const state = sessionState();
    state.loading.value = true;
    sessionModule.provideSession.mockReturnValue(state);
    const router = makeRouter();
    await router.push({ name: "home" });
    await router.isReady();
    const wrapper = shallowMount(App, { global: { plugins: [router] } });
    expect(wrapper.findComponent({ name: "LoadingStatus" }).exists()).toBe(true);
    state.loading.value = false;
    state.error.value = "Offline";
    await nextTick();
    await wrapper.get("button").trigger("click");
    expect(state.refresh).toHaveBeenCalledTimes(2);
  });

  it("redirects authenticated home sessions and signs out", async () => {
    const state = sessionState();
    state.user.value = { id: "user", role: "admin" };
    state.logout.mockImplementation(async () => {
      state.user.value = null;
    });
    sessionModule.provideSession.mockReturnValue(state);
    const router = makeRouter();
    await router.push({ name: "home" });
    await router.isReady();
    const wrapper = shallowMount(App, { attachTo: document.body, global: { plugins: [router] } });
    await flushPromises();
    expect(router.currentRoute.value.name).toBe("connections");

    wrapper.findComponent(PortalNavigation).vm.$emit("signOut");
    await flushPromises();
    expect(state.logout).toHaveBeenCalledOnce();
    expect(router.currentRoute.value.name).toBe("home");

    await router.push({ name: "connections" });
    await nextTick();
    expect(document.activeElement).toBe(wrapper.get("main").element);
    wrapper.unmount();
  });

  it("blocks non-admin users from admin routes", async () => {
    const state = sessionState();
    state.user.value = { id: "user", role: "user" };
    sessionModule.provideSession.mockReturnValue(state);
    const router = makeRouter();
    await router.push({ name: "admin" });
    await router.isReady();
    const wrapper = shallowMount(App, { global: { plugins: [router] } });
    expect(wrapper.text()).toContain("Administration access required");
  });
});
