import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { nextTick, shallowRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({ useSession: vi.fn() }));
vi.mock("../../../src/api/session", () => ({ useSession: session.useSession }));

import CopyButton from "../../../src/components/CopyButton.vue";
import DeleteConfirmation from "../../../src/components/DeleteConfirmation.vue";
import Feedback from "../../../src/components/Feedback.vue";
import LoadingStatus from "../../../src/components/LoadingStatus.vue";
import ModalDialog from "../../../src/components/ModalDialog.vue";
import NotFound from "../../../src/components/NotFound.vue";
import OneTimeSecretDialog from "../../../src/components/OneTimeSecretDialog.vue";
import Pagination from "../../../src/components/Pagination.vue";
import PasswordSignIn from "../../../src/components/PasswordSignIn.vue";
import PortalGrid from "../../../src/components/PortalGrid.vue";
import PortalNavigation from "../../../src/components/PortalNavigation.vue";
import SetupSteps from "../../../src/components/SetupSteps.vue";
import SignIn from "../../../src/components/SignIn.vue";
import SignInBackdrop from "../../../src/components/SignInBackdrop.vue";
import SignInProduct from "../../../src/components/SignInProduct.vue";
import UiIcon from "../../../src/components/UiIcon.vue";

function routerAt(name = "home") {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", name: "home", component: { template: "<div />" } },
      { path: "/connections", name: "connections", component: { template: "<div />" } },
      { path: "/connections/:connectorId/tools", name: "tools", component: { template: "<div />" } },
      { path: "/tokens", name: "tokens", component: { template: "<div />" } },
      { path: "/usage", name: "usage", component: { template: "<div />" } },
      { path: "/admin", name: "admin", component: { template: "<div />" } },
    ],
  });
  void router.push(name === "tools" ? { name, params: { connectorId: "jira" } } : { name });
  return router;
}

describe("shared components", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    session.useSession.mockReturnValue({
      loginUrl: shallowRef("/auth/login"),
      serviceAccountLoginEnabled: shallowRef(false),
      login: vi.fn().mockResolvedValue(undefined),
    });
  });

  it("renders status, icons, grid variants, and empty routes", () => {
    expect(mount(Feedback, { props: { error: "Error", notice: "Saved" } }).text()).toContain("Error");
    expect(mount(LoadingStatus, { props: { label: "Loading" } }).text()).toContain("Loading");
    expect(mount(PortalGrid, { props: { variant: "workspace" } }).classes()).toContain("portal-grid--workspace");
    expect(mount(UiIcon, { props: { name: "more" } }).find("svg").attributes("stroke-width")).toBe("2.8");
    expect(mount(UiIcon, { props: { name: "check" } }).find("svg").attributes("stroke-width")).toBe("1.7");
    expect(mount(SignInProduct).findAll("li")).toHaveLength(3);
    expect(mount(NotFound, { global: { plugins: [routerAt()] } }).text()).toContain("Page not found");
  });

  it("copies values, reports failures, and clears status after value changes", async () => {
    const write = vi.mocked(navigator.clipboard.writeText);
    const wrapper = mount(CopyButton, { props: { value: "secret", label: "Copy" } });
    await wrapper.get("button").trigger("click");
    expect(write).toHaveBeenCalledWith("secret");
    expect(wrapper.text()).toContain("Copied");

    await wrapper.setProps({ value: "changed" });
    expect(wrapper.text()).not.toContain("Copied");
    write.mockRejectedValueOnce(new Error("denied"));
    await wrapper.get("button").trigger("click");
    expect(wrapper.text()).toContain("Select the text");
  });

  it("opens, dismisses, and protects pending modal dialogs", async () => {
    const wrapper = mount(ModalDialog, {
      props: { title: "Confirm", description: "Details", danger: true, wide: true },
      slots: { default: "Body", footer: "Footer" },
    });
    const dialog = wrapper.get("dialog");
    expect(dialog.attributes()).toHaveProperty("open");
    expect(wrapper.classes()).toContain("admin-dialog-wide");
    await wrapper.get("button").trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);

    const pending = mount(ModalDialog, { props: { title: "Busy", pending: true } });
    await pending.get("dialog").trigger("cancel");
    expect(pending.emitted("close")).toBeUndefined();
    (pending.vm as unknown as { close: () => void }).close();
    expect(pending.emitted("close")).toHaveLength(1);
  });

  it("emits confirmation and secret-dialog close actions", async () => {
    const confirmation = mount(DeleteConfirmation, {
      props: { title: "Delete", description: "Forever", action: "Delete", pending: false, error: "Failed" },
    });
    const buttons = confirmation.findAll("button");
    await buttons.at(-1)!.trigger("click");
    expect(confirmation.emitted("confirm")).toHaveLength(1);
    await buttons[1]!.trigger("click");
    expect(confirmation.emitted("close")).toHaveLength(1);

    const secret = mount(OneTimeSecretDialog, {
      props: { title: "Token", description: "Once", secret: "abc", secretLabel: "Secret", copyLabel: "Copy" },
      slots: { default: "Keep it safe" },
    });
    expect(secret.text()).toContain("abc");
    await secret.findAll("button").at(-1)!.trigger("click");
    expect(secret.emitted("close")).toHaveLength(1);
  });

  it("paginates and renders setup progress", async () => {
    const pagination = mount(Pagination, { props: { page: 2, pages: 3, label: "Pages" } });
    const buttons = pagination.findAll("button");
    await buttons[0]!.trigger("click");
    await buttons[1]!.trigger("click");
    expect(pagination.emitted("change")).toEqual([[1], [3]]);
    await pagination.setProps({ page: 1 });
    expect(buttons[0]!.attributes()).toHaveProperty("disabled");
    expect(mount(Pagination, { props: { page: 1, pages: 1, label: "Pages" } }).html()).toBe("<!--v-if-->");

    const steps = mount(SetupSteps, { props: { steps: ["One", "Two", "Three"], active: 1 } });
    expect(steps.findAll("li")[0]!.classes()).toContain("complete");
    expect(steps.findAll("li")[1]!.attributes("aria-current")).toBe("step");
  });

  it("toggles the decorative sign-in animation", async () => {
    const wrapper = mount(SignInBackdrop);
    expect(wrapper.get("button").text()).toContain("Pause");
    await wrapper.get("button").trigger("click");
    expect(wrapper.get("button").text()).toContain("Resume");
    expect(wrapper.get(".sign-in-backdrop").classes()).toContain("sign-in-backdrop--paused");
  });

  it("renders OIDC-only and service-account sign-in choices", async () => {
    const loginUrl = shallowRef("/auth/login");
    const enabled = shallowRef(false);
    session.useSession.mockReturnValue({ loginUrl, serviceAccountLoginEnabled: enabled, login: vi.fn() });
    const wrapper = mount(SignIn, { global: { plugins: [routerAt()] } });
    expect(wrapper.findComponent(PasswordSignIn).exists()).toBe(false);
    expect(wrapper.get("a").classes()).toContain("button-primary");

    enabled.value = true;
    await nextTick();
    expect(wrapper.findComponent(PasswordSignIn).exists()).toBe(true);
    expect(wrapper.text()).toContain("or");
  });

  it("signs in service accounts, toggles password visibility, and redirects", async () => {
    const login = vi.fn().mockResolvedValue(undefined);
    session.useSession.mockReturnValue({ login });
    const router = routerAt("usage");
    await router.isReady();
    const wrapper = mount(PasswordSignIn, { attachTo: document.body, global: { plugins: [router] } });
    const inputs = wrapper.findAll("input");
    await inputs[0]!.setValue("  robot  ");
    await inputs[1]!.setValue("secret");
    await wrapper.get(".password-toggle").trigger("click");
    expect(inputs[1]!.attributes("type")).toBe("text");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(login).toHaveBeenCalledWith("robot", "secret");
    expect(router.currentRoute.value.name).toBe("connections");
    wrapper.unmount();
  });

  it("keeps failed sign-ins on the home route and focuses the password", async () => {
    const login = vi.fn().mockRejectedValue(new Error("denied"));
    session.useSession.mockReturnValue({ login });
    const router = routerAt();
    await router.isReady();
    const wrapper = mount(PasswordSignIn, { attachTo: document.body, global: { plugins: [router] } });
    const inputs = wrapper.findAll("input");
    await inputs[0]!.setValue("robot");
    await inputs[1]!.setValue("secret");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("could not be completed");
    expect(document.activeElement).toBe(inputs[1]!.element);
    expect(router.currentRoute.value.name).toBe("home");
    wrapper.unmount();
  });

  it("renders guest, user, admin, and service-account navigation", async () => {
    const router = routerAt("tools");
    await router.isReady();
    const guest = mount(PortalNavigation, {
      props: { user: null, signingOut: false },
      global: { plugins: [router] },
    });
    expect(guest.classes()).toContain("portal-navigation--guest");

    const user = { id: "u", role: "user", display_name: "Ada Lovelace", email: "ada@example.test" } as never;
    const navigation = mount(PortalNavigation, {
      props: { user, signingOut: false },
      global: { plugins: [router] },
    });
    expect(navigation.text()).not.toContain("Administration");
    expect(navigation.text()).toContain("AL");
    expect(navigation.find("[aria-current='location']").exists()).toBe(true);
    await navigation.get("button").trigger("click");
    expect(navigation.emitted("signOut")).toHaveLength(1);

    await navigation.setProps({
      user: { id: "s", role: "admin", display_name: "", email: null, account_type: "service_account", login: "robot" } as never,
    });
    expect(navigation.text()).toContain("Administration");
    expect(navigation.text()).toContain("Service account");
  });
});
