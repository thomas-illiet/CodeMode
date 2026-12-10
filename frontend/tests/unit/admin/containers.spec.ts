import { flushPromises, mount, shallowMount } from "@vue/test-utils";
import { nextTick, shallowRef } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  users: vi.fn(),
  setRole: vi.fn(),
  deleteUser: vi.fn(),
  catalog: vi.fn(),
  userCatalog: vi.fn(),
  userConnector: vi.fn(),
  updateUserConnector: vi.fn(),
  probeConnector: vi.fn(),
  connectorUsers: vi.fn(),
  deleteConnector: vi.fn(),
  listServices: vi.fn(),
  updateService: vi.fn(),
  rotatePassword: vi.fn(),
  suspendService: vi.fn(),
  deleteService: vi.fn(),
}));

const session = vi.hoisted(() => ({ useSession: vi.fn() }));

vi.mock("../../../src/api/session", () => ({ useSession: session.useSession }));
vi.mock("../../../src/api/client", () => ({
  adminApi: {
    users: api.users,
    setRole: api.setRole,
    deleteUser: api.deleteUser,
    catalog: api.catalog,
    userCatalog: api.userCatalog,
    userConnector: api.userConnector,
    updateUserConnector: api.updateUserConnector,
    probeConnector: api.probeConnector,
    connectorUsers: api.connectorUsers,
    deleteConnector: api.deleteConnector,
  },
  serviceAccountsApi: {
    list: api.listServices,
    update: api.updateService,
    rotatePassword: api.rotatePassword,
    setSuspended: api.suspendService,
    delete: api.deleteService,
  },
  failureMessage: () => "Request failed",
}));

import AdminCatalog from "../../../src/admin/AdminCatalog.vue";
import AdminSearch from "../../../src/admin/AdminSearch.vue";
import AdminServiceAccounts from "../../../src/admin/AdminServiceAccounts.vue";
import AdminUserTable from "../../../src/admin/AdminUserTable.vue";
import AdminUsers from "../../../src/admin/AdminUsers.vue";
import CatalogFilters from "../../../src/admin/CatalogFilters.vue";
import CatalogItem from "../../../src/admin/CatalogItem.vue";
import ConnectorUsers from "../../../src/admin/ConnectorUsers.vue";
import ServiceAccountCreateDialog from "../../../src/admin/ServiceAccountCreateDialog.vue";
import ServiceAccountEditDialog from "../../../src/admin/ServiceAccountEditDialog.vue";
import ServiceAccountPasswordDialog from "../../../src/admin/ServiceAccountPasswordDialog.vue";
import ServiceAccountSecretDialog from "../../../src/admin/ServiceAccountSecretDialog.vue";
import ServiceAccountStatisticsDialog from "../../../src/admin/ServiceAccountStatisticsDialog.vue";
import ServiceAccountTable from "../../../src/admin/ServiceAccountTable.vue";
import UserCatalogEditor from "../../../src/admin/UserCatalogEditor.vue";
import UserStatisticsDialog from "../../../src/admin/UserStatisticsDialog.vue";
import CatalogEditor from "../../../src/catalog/CatalogEditor.vue";
import DeleteConfirmation from "../../../src/components/DeleteConfirmation.vue";
import Pagination from "../../../src/components/Pagination.vue";

const person = {
  id: "person",
  display_name: "Ada",
  email: "ada@example.test",
  role: "user",
  suspended: false,
};

const service = {
  id: "service",
  login: "robot",
  display_name: "Build Robot",
  suspended: false,
  password_changed_at: null,
};

const draft = {
  id: "jira",
  revision: 3,
  profile_id: "jira",
  namespace: "jira",
  label: "Jira",
  description: "Tickets",
  tags: ["engineering"],
  allowed_tools: [{ name: "get_issue" }],
  enabled: true,
  archived: false,
  endpoint: "https://jira.example/mcp",
  icon: null,
};

const userConnector = {
  id: "private",
  label: "Private",
  description: "Personal server",
  tags: ["personal"],
  enabled: false,
  archived: false,
  icon: null,
  owner_id: "owner",
  owner_name: "Owner",
  owner_email: "owner@example.test",
};

describe("admin containers", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    session.useSession.mockReturnValue({ user: shallowRef({ id: "current" }) });
    api.users.mockResolvedValue({ items: [person], total: 1, page: 1, page_count: 2 });
    api.setRole.mockResolvedValue(undefined);
    api.deleteUser.mockResolvedValue(undefined);
    api.catalog.mockResolvedValue({ items: [draft], profiles: [], total: 1 });
    api.userCatalog.mockResolvedValue({ items: [userConnector], total: 1 });
    api.userConnector.mockResolvedValue(userConnector);
    api.updateUserConnector.mockResolvedValue(userConnector);
    api.probeConnector.mockResolvedValue({ status: "ready", tools: ["get_issue"] });
    api.connectorUsers.mockResolvedValue({
      items: [{
        principal_id: "person",
        display_name: "Ada",
        login: "ada",
        account_type: "service_account",
        configured: true,
        enabled: true,
        status: "connected",
      }],
      page: 1,
      page_count: 2,
      total: 1,
    });
    api.deleteConnector.mockResolvedValue(undefined);
    api.listServices.mockResolvedValue({ items: [service], total: 1, page: 1, page_count: 2 });
    api.updateService.mockResolvedValue(service);
    api.rotatePassword.mockResolvedValue({ account: service, password: "new-password" });
    api.suspendService.mockResolvedValue(undefined);
    api.deleteService.mockResolvedValue(undefined);
  });

  it("searches, pages, changes roles, opens statistics, and deletes users", async () => {
    const wrapper = shallowMount(AdminUsers, { attachTo: document.body });
    await flushPromises();
    const table = wrapper.findComponent(AdminUserTable);
    expect(table.exists()).toBe(true);
    table.vm.$emit("role", person);
    await flushPromises();
    expect(api.setRole).toHaveBeenCalledWith("person", "admin");
    table.vm.$emit("role", { ...person, role: "admin" });
    await flushPromises();
    expect(api.setRole).toHaveBeenLastCalledWith("person", "user");

    table.vm.$emit("statistics", person);
    await nextTick();
    expect(wrapper.findComponent(UserStatisticsDialog).exists()).toBe(true);
    wrapper.findComponent(UserStatisticsDialog).vm.$emit("close");

    table.vm.$emit("delete", person);
    await nextTick();
    wrapper.findComponent(DeleteConfirmation).vm.$emit("confirm");
    await flushPromises();
    expect(api.deleteUser).toHaveBeenCalledWith("person");

    wrapper.findComponent(AdminSearch).vm.$emit("search", "ada");
    wrapper.findComponent(AdminSearch).vm.$emit("search", "ada");
    wrapper.findComponent(Pagination).vm.$emit("change", 2);
    await flushPromises();
    expect(api.users).toHaveBeenLastCalledWith("ada", 2, expect.any(AbortSignal));
  });

  it("runs the complete service-account lifecycle", async () => {
    const wrapper = shallowMount(AdminServiceAccounts, { attachTo: document.body });
    await flushPromises();
    expect(wrapper.findComponent(ServiceAccountCreateDialog).exists()).toBe(false);
    await wrapper.get('button[aria-haspopup="dialog"]').trigger("click");
    const createDialog = wrapper.findComponent(ServiceAccountCreateDialog);
    createDialog.vm.$emit("close");
    createDialog.vm.$emit("created", { account: service, password: "initial" });
    await nextTick();
    expect(wrapper.findComponent(ServiceAccountCreateDialog).exists()).toBe(false);
    expect(wrapper.findComponent(ServiceAccountSecretDialog).exists()).toBe(true);
    wrapper.findComponent(ServiceAccountSecretDialog).vm.$emit("close");

    const table = wrapper.findComponent(ServiceAccountTable);
    table.vm.$emit("edit", service);
    await nextTick();
    wrapper.findComponent(ServiceAccountEditDialog).vm.$emit("close");
    table.vm.$emit("edit", service);
    await nextTick();
    wrapper.findComponent(ServiceAccountEditDialog).vm.$emit("save", "Renamed");
    await flushPromises();
    expect(api.updateService).toHaveBeenCalledWith("service", "Renamed");

    table.vm.$emit("rotate", service);
    await nextTick();
    wrapper.findComponent(ServiceAccountPasswordDialog).vm.$emit("close");
    table.vm.$emit("rotate", service);
    await nextTick();
    wrapper.findComponent(ServiceAccountPasswordDialog).vm.$emit("confirm");
    await flushPromises();
    expect(api.rotatePassword).toHaveBeenCalledWith("service");
    expect(wrapper.findComponent(ServiceAccountSecretDialog).props("rotated")).toBe(true);
    wrapper.findComponent(ServiceAccountSecretDialog).vm.$emit("close");

    table.vm.$emit("suspension", service);
    await flushPromises();
    expect(api.suspendService).toHaveBeenCalledWith("service", true);
    table.vm.$emit("suspension", { ...service, suspended: true });
    await flushPromises();
    expect(api.suspendService).toHaveBeenLastCalledWith("service", false);
    table.vm.$emit("statistics", service);
    await nextTick();
    expect(wrapper.findComponent(ServiceAccountStatisticsDialog).exists()).toBe(true);
    wrapper.findComponent(ServiceAccountStatisticsDialog).vm.$emit("close");

    table.vm.$emit("delete", service);
    await nextTick();
    wrapper.findComponent(DeleteConfirmation).vm.$emit("close");
    table.vm.$emit("delete", service);
    await nextTick();
    wrapper.findComponent(DeleteConfirmation).vm.$emit("confirm");
    await flushPromises();
    expect(api.deleteService).toHaveBeenCalledWith("service");

    wrapper.findComponent(AdminSearch).vm.$emit("search", "robot");
    wrapper.findComponent(AdminSearch).vm.$emit("search", "robot");
    wrapper.findComponent(Pagination).vm.$emit("change", 2);
    await flushPromises();
    expect(api.listServices).toHaveBeenLastCalledWith("robot", 2, expect.any(AbortSignal));
  });

  it("lists connector users, maps statuses, searches, and paginates", async () => {
    api.connectorUsers.mockResolvedValueOnce({
      items: [
        { principal_id: "one", display_name: "", login: "robot", account_type: "service_account", configured: false, enabled: false, status: "reconnect" },
        { principal_id: "two", display_name: "", login: null, account_type: "oidc", configured: false, enabled: false, status: "disconnected" },
        { principal_id: "three", display_name: "", login: null, account_type: "oidc", configured: true, enabled: true, status: "rate_limited" },
      ],
      page: 1,
      page_count: 2,
      total: 3,
    });
    const wrapper = mount(ConnectorUsers, { props: { connectorId: "jira", label: "Jira" } });
    await flushPromises();
    expect(wrapper.text()).toContain("New token required");
    expect(wrapper.text()).toContain("Not configured");
    expect(wrapper.text()).toContain("Rate limited");
    wrapper.findComponent(AdminSearch).vm.$emit("search", "robot");
    wrapper.findComponent(Pagination).vm.$emit("change", 2);
    await flushPromises();
    expect(api.connectorUsers).toHaveBeenLastCalledWith("jira", "robot", 2, expect.any(AbortSignal));
    await wrapper.findAll("button").at(-1)!.trigger("click");
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("tests shared catalog items and edits user-owned items", async () => {
    const shared = mount(CatalogItem, { props: { item: draft as never, locked: false } });
    await shared.get("button[aria-label='Test Jira']").trigger("click");
    await flushPromises();
    expect(shared.text()).toContain("Connection verified");
    expect(shared.text()).toContain("1 approved tool");
    await shared.get("button[aria-label='Edit Jira']").trigger("click");
    await shared.get("button[aria-label='User connections for Jira']").trigger("click");
    await shared.get("button[aria-label='Delete Jira']").trigger("click");
    expect(shared.emitted("edit")).toBeTruthy();
    expect(shared.emitted("users")).toBeTruthy();
    expect(shared.emitted("delete")).toBeTruthy();

    api.probeConnector.mockResolvedValueOnce({ status: "personal", tools: [] });
    await shared.get("button[aria-label='Test Jira']").trigger("click");
    await flushPromises();
    expect(shared.text()).toContain("own credentials");
    api.probeConnector.mockResolvedValueOnce({ status: "unavailable", tools: [] });
    await shared.get("button[aria-label='Test Jira']").trigger("click");
    await flushPromises();
    expect(shared.text()).toContain("could not reach");

    const owned = mount(CatalogItem, { attachTo: document.body, props: { item: userConnector as never, locked: false } });
    const edit = owned.get<HTMLButtonElement>("button");
    await edit.trigger("click");
    expect(owned.emitted("editUser")?.[0]?.[0]).toEqual(userConnector);
    expect(owned.emitted("editUser")?.[0]?.[1]).toBe(edit.element);
    owned.unmount();
  });

  it("loads user connector editors and forwards saved state", async () => {
    const wrapper = shallowMount(UserCatalogEditor, { props: { connectorId: "private", label: "Private" } });
    await flushPromises();
    expect(wrapper.findComponent(CatalogEditor).exists()).toBe(true);
    wrapper.findComponent(CatalogEditor).vm.$emit("saved", "Updated");
    expect(wrapper.emitted("saved")).toEqual([["Updated"]]);
    wrapper.findComponent(CatalogEditor).vm.$emit("close");
    expect(wrapper.emitted("close")).toHaveLength(1);

    api.userConnector.mockRejectedValueOnce(new Error("offline"));
    const failed = mount(UserCatalogEditor, { props: { connectorId: "missing", label: "Missing" } });
    await flushPromises();
    expect(failed.text()).toContain("Request failed");
    await failed.findAll("button").find((button) => button.text() === "Cancel")!.trigger("click");
    failed.findComponent({ name: "ModalDialog" }).vm.$emit("close");
    expect(failed.emitted("close")?.length).toBeGreaterThanOrEqual(1);
    await failed.findAll("button").find((button) => button.text() === "Retry")!.trigger("click");
    await flushPromises();
  });

  it("filters, edits, inspects, switches ownership, and deletes catalog entries", async () => {
    const wrapper = shallowMount(AdminCatalog, { attachTo: document.body });
    await flushPromises();
    const filters = wrapper.findComponent(CatalogFilters);
    filters.vm.$emit("update:query", "missing");
    await nextTick();
    expect(wrapper.text()).toContain("No MCPs match");
    await wrapper.get(".catalog-empty button").trigger("click");

    const item = wrapper.findComponent(CatalogItem);
    item.vm.$emit("edit", draft);
    await nextTick();
    expect(wrapper.findComponent(CatalogEditor).exists()).toBe(true);
    wrapper.findComponent(CatalogEditor).vm.$emit("saved", "Saved");
    wrapper.findComponent(CatalogEditor).vm.$emit("close");

    item.vm.$emit("users", draft);
    await nextTick();
    expect(wrapper.text()).toContain("MCP catalog");

    item.vm.$emit("delete", draft);
    await nextTick();
    wrapper.findComponent(DeleteConfirmation).vm.$emit("confirm");
    await flushPromises();
    expect(api.deleteConnector).toHaveBeenCalledWith("jira", 3);

    filters.vm.$emit("update:ownership", "user");
    await flushPromises();
    expect(api.userCatalog).toHaveBeenCalled();

    const trigger = document.createElement("button");
    document.body.append(trigger);
    wrapper.findComponent(CatalogItem).vm.$emit("editUser", userConnector, trigger);
    await nextTick();
    expect(wrapper.findComponent(UserCatalogEditor).exists()).toBe(true);
    wrapper.findComponent(UserCatalogEditor).vm.$emit("close");
    await nextTick();
    expect(document.activeElement).toBe(trigger);
    trigger.remove();
  });

  it("renders and retries empty and failed account directories", async () => {
    api.users.mockRejectedValueOnce(new Error("offline"));
    const failedUsers = mount(AdminUsers);
    await flushPromises();
    expect(failedUsers.text()).toContain("Request failed");
    await failedUsers.get("button").trigger("click");
    await flushPromises();

    api.users.mockResolvedValueOnce({ items: [], total: 0, page: 1, page_count: 1 });
    const emptyUsers = mount(AdminUsers);
    await flushPromises();
    expect(emptyUsers.text()).toContain("No users have signed in yet");

    api.listServices.mockRejectedValueOnce(new Error("offline"));
    const failedServices = mount(AdminServiceAccounts);
    await flushPromises();
    expect(failedServices.text()).toContain("Request failed");
    await failedServices.get("button").trigger("click");
    await flushPromises();

    api.listServices.mockResolvedValueOnce({ items: [], total: 0, page: 1, page_count: 1 });
    const emptyServices = mount(AdminServiceAccounts);
    await flushPromises();
    expect(emptyServices.text()).toContain("No service accounts have been created yet");
  });
});
