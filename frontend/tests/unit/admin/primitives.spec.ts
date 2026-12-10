import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { nextTick } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  create: vi.fn(),
  serviceUsage: vi.fn(),
  userUsage: vi.fn(),
}));

vi.mock("../../../src/api/client", () => ({
  serviceAccountsApi: { create: api.create, usage: api.serviceUsage },
  adminApi: { userUsage: api.userUsage },
  failureMessage: () => "Request failed",
}));

import AdminActions from "../../../src/admin/AdminActions.vue";
import AdminPage from "../../../src/admin/AdminPage.vue";
import AdminSearch from "../../../src/admin/AdminSearch.vue";
import AdminUserTable from "../../../src/admin/AdminUserTable.vue";
import CatalogFilters from "../../../src/admin/CatalogFilters.vue";
import ServiceAccountCreateDialog from "../../../src/admin/ServiceAccountCreateDialog.vue";
import ServiceAccountEditDialog from "../../../src/admin/ServiceAccountEditDialog.vue";
import ServiceAccountPasswordDialog from "../../../src/admin/ServiceAccountPasswordDialog.vue";
import ServiceAccountSecretDialog from "../../../src/admin/ServiceAccountSecretDialog.vue";
import ServiceAccountStatisticsDialog from "../../../src/admin/ServiceAccountStatisticsDialog.vue";
import ServiceAccountTable from "../../../src/admin/ServiceAccountTable.vue";
import UserStatisticsDialog from "../../../src/admin/UserStatisticsDialog.vue";
import UsageDashboard from "../../../src/usage/UsageDashboard.vue";

const user = {
  id: "user",
  display_name: "Ada Lovelace",
  email: "ada@example.test",
  role: "user",
  suspended: false,
};

const serviceAccount = {
  id: "service",
  login: "robot",
  display_name: "Build Robot",
  suspended: false,
  password_changed_at: null,
};

function adminRouter() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/admin/:section?", name: "admin", component: { template: "<div />" } }],
  });
  void router.push({ name: "admin" });
  return router;
}

describe("admin primitives", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.create.mockResolvedValue({ account: serviceAccount, password: "generated" });
    api.serviceUsage.mockResolvedValue({ totals: {}, series: [], updated_at: null });
    api.userUsage.mockResolvedValue({ totals: {}, series: [], updated_at: null });
  });

  afterEach(() => vi.useRealTimers());

  it("closes action menus after actions, escape, outside click, and focus loss", async () => {
    const wrapper = mount(AdminActions, {
      attachTo: document.body,
      props: { label: "More actions" },
      slots: { default: "<button type='button'>Run</button><button type='button' disabled>Disabled</button>" },
    });
    const details = wrapper.get<HTMLDetailsElement>("details");
    const trigger = wrapper.get<HTMLElement>("summary");

    details.element.open = true;
    await wrapper.get("button").trigger("click");
    expect(details.element.open).toBe(false);
    expect(document.activeElement).toBe(trigger.element);

    details.element.open = true;
    await wrapper.findAll("button")[1]!.trigger("click");
    expect(details.element.open).toBe(true);

    await details.trigger("keydown", { key: "Escape" });
    await details.trigger("focusout", { relatedTarget: null });
    details.element.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    expect(details.element.open).toBe(false);

    details.element.open = true;
    await details.trigger("keydown", { key: "Escape" });
    expect(details.element.open).toBe(false);

    details.element.open = true;
    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    await nextTick();
    expect(details.element.open).toBe(false);

    details.element.open = true;
    await details.trigger("focusout", { relatedTarget: document.body });
    expect(details.element.open).toBe(false);
    wrapper.unmount();
  });

  it("debounces, submits, and focuses admin search", async () => {
    vi.useFakeTimers();
    const update = vi.fn();
    const wrapper = mount(AdminSearch, {
      attachTo: document.body,
      props: { label: "Search", modelValue: "", "onUpdate:modelValue": update },
    });
    await wrapper.get("input").setValue(" ada ");
    vi.advanceTimersByTime(250);
    expect(update).toHaveBeenCalledWith(" ada ");
    expect(wrapper.emitted("search")).toEqual([["ada"]]);
    await wrapper.get("form").trigger("submit");
    (wrapper.vm as unknown as { focus: () => void }).focus();
    expect(document.activeElement).toBe(wrapper.get("input").element);
    wrapper.unmount();
  });

  it("updates catalog filters and formats counts", async () => {
    const wrapper = mount(CatalogFilters, {
      props: { query: "", status: "", ownership: "shared", matches: 1, total: 3 },
    });
    expect(wrapper.text()).toContain("1 of 3 MCPs");
    expect(wrapper.get("input").attributes("placeholder")).toContain("ID");
    await wrapper.setProps({ ownership: "user", matches: 1, total: 1 });
    expect(wrapper.get("input").attributes("placeholder")).toContain("owner");
    expect(wrapper.text()).toContain("1 MCP");
    await wrapper.setProps({ total: undefined });
    expect(wrapper.find("[role='status']").exists()).toBe(false);
    await wrapper.get("input").setValue("oauth");
    await wrapper.findAll("select")[0]!.setValue("shared");
    await wrapper.findAll("select")[1]!.setValue("enabled");
    expect(wrapper.emitted("update:query")?.at(-1)).toEqual(["oauth"]);
    expect(wrapper.emitted("update:ownership")?.at(-1)).toEqual(["shared"]);
    expect(wrapper.emitted("update:status")?.at(-1)).toEqual(["enabled"]);
  });

  it("renders users and emits all permitted table actions", async () => {
    const accounts = [
      user,
      { ...user, id: "admin", display_name: "", email: null, role: "admin", suspended: true },
    ];
    const wrapper = mount(AdminUserTable, { props: { accounts: accounts as never, ownId: "user", locked: false } });
    expect(wrapper.text()).toContain("AL");
    expect(wrapper.text()).toContain("Administrator");
    expect(wrapper.text()).toContain("Suspended");
    const actions = wrapper.findAll("button");
    await actions.find((button) => button.text().includes("View statistics"))!.trigger("click");
    await actions.find((button) => button.text().includes("Remove admin"))!.trigger("click");
    await actions.find((button) => button.text().includes("Delete user"))!.trigger("click");
    expect(wrapper.emitted("statistics")).toBeTruthy();
    expect(wrapper.emitted("role")).toBeTruthy();
    expect(wrapper.emitted("delete")).toBeTruthy();
  });

  it("formats service accounts and emits every table action", async () => {
    const accounts = [
      serviceAccount,
      { ...serviceAccount, id: "other", display_name: "", suspended: true, password_changed_at: "2026-01-01T00:00:00Z" },
    ];
    const wrapper = mount(ServiceAccountTable, { props: { accounts: accounts as never, locked: false } });
    expect(wrapper.text()).toContain("Never");
    expect(wrapper.text()).toContain("Suspended");
    for (const label of ["View statistics", "Edit display", "Generate new", "Suspend account", "Delete service"]) {
      await wrapper.findAll("button").find((button) => button.text().includes(label))!.trigger("click");
    }
    expect(wrapper.emitted("statistics")).toBeTruthy();
    expect(wrapper.emitted("edit")).toBeTruthy();
    expect(wrapper.emitted("rotate")).toBeTruthy();
    expect(wrapper.emitted("suspension")).toBeTruthy();
    expect(wrapper.emitted("delete")).toBeTruthy();
  });

  it("creates a service account with trimmed values and closes the dialog", async () => {
    const wrapper = mount(ServiceAccountCreateDialog);
    const inputs = wrapper.findAll("input");
    await inputs[0]!.setValue("  robot  ");
    await inputs[1]!.setValue("  Build Robot  ");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.create).toHaveBeenCalledWith("robot", "Build Robot");
    expect(wrapper.emitted("created")?.[0]?.[0]).toMatchObject({ password: "generated" });
    expect(wrapper.emitted("close")).toHaveLength(1);
    expect(wrapper.get<HTMLDialogElement>("dialog").element.open).toBe(false);
  });

  it("keeps creation errors in the dialog and lets the administrator cancel", async () => {
    api.create.mockRejectedValueOnce(new Error("duplicate login"));
    const wrapper = mount(ServiceAccountCreateDialog);
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(wrapper.text()).toContain("Request failed");
    expect(wrapper.get<HTMLDialogElement>("dialog").element.open).toBe(true);
    expect(wrapper.emitted("created")).toBeUndefined();

    await wrapper.findAll("button").find((button) => button.text() === "Cancel")!.trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("edits, rotates, and displays one-time service-account credentials", async () => {
    const edit = mount(ServiceAccountEditDialog, {
      props: { account: serviceAccount as never, pending: false, error: "" },
    });
    await edit.get("input").setValue("  Renamed  ");
    await edit.get("form").trigger("submit");
    expect(edit.emitted("save")).toEqual([["Renamed"]]);
    await edit.findAll("button")[0]!.trigger("click");
    expect(edit.emitted("close")).toHaveLength(1);

    const password = mount(ServiceAccountPasswordDialog, {
      props: { account: serviceAccount as never, pending: false },
    });
    await password.findAll("button").at(-1)!.trigger("click");
    expect(password.emitted("confirm")).toHaveLength(1);
    await password.findAll("button").find((button) => button.text() === "Cancel")!.trigger("click");
    expect(password.emitted("close")).toHaveLength(1);
    await password.setProps({ account: { ...serviceAccount, display_name: "" } as never, pending: true });
    expect(password.text()).toContain("Generate a new password for robot");
    expect(password.text()).toContain("Generating…");

    const secret = mount(ServiceAccountSecretDialog, {
      props: { issued: { account: serviceAccount, password: "generated" } as never },
    });
    expect(secret.text()).toContain("robot");
    await secret.setProps({ rotated: true });
    expect(secret.findComponent({ name: "OneTimeSecretDialog" }).props("title")).toBe("Password replaced");
    secret.findComponent({ name: "OneTimeSecretDialog" }).vm.$emit("close");
    expect(secret.emitted("close")).toHaveLength(1);
  });

  it("delegates account and user statistics loaders", async () => {
    const service = mount(ServiceAccountStatisticsDialog, {
      props: { account: serviceAccount as never },
      global: { stubs: { UsageDashboard: true } },
    });
    const serviceLoad = service.findComponent(UsageDashboard).props("load") as (days: 7, signal: AbortSignal) => Promise<unknown>;
    const signal = new AbortController().signal;
    await serviceLoad(7, signal);
    expect(api.serviceUsage).toHaveBeenCalledWith("service", 7, signal);
    await service.get("button").trigger("click");
    expect(service.emitted("close")).toHaveLength(1);

    const person = mount(UserStatisticsDialog, {
      props: { principalId: "user", label: "Ada" },
      global: { stubs: { UsageDashboard: true } },
    });
    const userLoad = person.findComponent(UsageDashboard).props("load") as (days: 30, signal: AbortSignal) => Promise<unknown>;
    await userLoad(30, signal);
    expect(api.userUsage).toHaveBeenCalledWith("user", 30, signal);
    await person.get("button").trigger("click");
    expect(person.emitted("close")).toHaveLength(1);
  });

  it("selects every administration section", async () => {
    const router = adminRouter();
    await router.isReady();
    const wrapper = mount(AdminPage, {
      props: { section: "" },
      global: {
        plugins: [router],
        stubs: {
          AdminCatalog: { template: "<div>Catalog</div>" },
          AdminUsers: { template: "<div>Users</div>" },
          AdminServiceAccounts: { template: "<div>Accounts</div>" },
          UsageDashboard: { template: "<div>Usage</div>" },
        },
      },
    });
    expect(wrapper.text()).toContain("Administration");
    for (const section of ["connectors", "users", "service-accounts", "usage", "missing"]) {
      await wrapper.setProps({ section });
      expect(wrapper.html()).toBeTruthy();
    }
    expect(wrapper.text()).toContain("Section not found");
  });
});
