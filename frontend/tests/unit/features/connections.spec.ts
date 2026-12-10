import { flushPromises, mount, shallowMount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { nextTick } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  list: vi.fn(),
  save: vi.fn(),
  saveCredentials: vi.fn(),
  setEnabled: vi.fn(),
  remove: vi.fn(),
  test: vi.fn(),
  getPrivate: vi.fn(),
  deletePrivate: vi.fn(),
  testPrivate: vi.fn(),
}));

vi.mock("../../../src/api/client", () => ({
  connectionsApi: {
    list: api.list,
    save: api.save,
    saveCredentials: api.saveCredentials,
    setEnabled: api.setEnabled,
    remove: api.remove,
    test: api.test,
  },
  privateConnectorsApi: {
    get: api.getPrivate,
    delete: api.deletePrivate,
    test: api.testPrivate,
  },
  failureMessage: () => "Request failed",
}));

import CatalogEditor from "../../../src/catalog/CatalogEditor.vue";
import ConnectionCard from "../../../src/connections/ConnectionCard.vue";
import ConnectionFilters from "../../../src/connections/ConnectionFilters.vue";
import ConnectionsPage from "../../../src/connections/ConnectionsPage.vue";
import CredentialDialog from "../../../src/connections/CredentialDialog.vue";
import ManagedCredentialDialog from "../../../src/connections/ManagedCredentialDialog.vue";
import PrivateConnectorManagement from "../../../src/connections/PrivateConnectorManagement.vue";
import DeleteConfirmation from "../../../src/components/DeleteConfirmation.vue";

const connector = {
  id: "jira",
  label: "Jira",
  description: "Tickets",
  tags: ["Engineering"],
  credential_mode: "personal",
  authentication_method: "bearer",
  status: "connected",
  globally_enabled: true,
  enabled: true,
  private_connector: false,
  icon: null,
  active_count: 2,
};

const list = {
  items: [connector],
  total: 1,
  filters: { q: "", tag: "", type: "", status: "" },
  options: {
    tags: [{ value: "engineering", label: "Engineering" }],
    types: [{ value: "personal", label: "Personal" }],
    statuses: [{ value: "connected", label: "Connected" }],
  },
};

function makeRouter(query: Record<string, string> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/connections", name: "connections", component: { template: "<div />" } },
      { path: "/connections/:connectorId/tools", name: "tools", component: { template: "<div />" } },
    ],
  });
  void router.push({ name: "connections", query });
  return router;
}

describe("connection features", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.list.mockResolvedValue(list);
    api.save.mockResolvedValue(undefined);
    api.saveCredentials.mockResolvedValue(undefined);
    api.setEnabled.mockResolvedValue(undefined);
    api.remove.mockResolvedValue(undefined);
    api.test.mockResolvedValue({ ok: true });
    api.getPrivate.mockResolvedValue({ ...connector, private_connector: true, revision: 3 });
    api.deletePrivate.mockResolvedValue(undefined);
    api.testPrivate.mockResolvedValue({ status: "ready" });
  });

  it("saves and clears a personal token dialog", async () => {
    const wrapper = mount(CredentialDialog, {
      props: { connectorId: "jira", label: "Jira", action: "Add token", open: true },
    });
    await wrapper.get("input").setValue("secret");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.save).toHaveBeenCalledWith("jira", "secret");
    expect(wrapper.emitted("saved")).toHaveLength(1);
    expect(wrapper.emitted("close")).toHaveLength(1);

    await wrapper.setProps({ open: false });
    expect(wrapper.html()).toBe("<!--v-if-->");
  });

  it("reviews and saves managed credentials", async () => {
    const wrapper = mount(ManagedCredentialDialog, {
      attachTo: document.body,
      props: { connectorId: "jira", label: "Jira", action: "Set up", method: "bearer" },
    });
    await wrapper.get("input[type='password']").setValue("secret");
    await wrapper.get("form").trigger("submit");
    await nextTick();
    expect(wrapper.text()).toContain("Review your access");
    expect(document.activeElement?.textContent).toContain("Review your access");

    await wrapper.findAll("button").find((button) => button.text() === "Back")!.trigger("click");
    expect(wrapper.text()).toContain("Bearer token");
    await wrapper.get("form").trigger("submit");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.saveCredentials).toHaveBeenCalledWith("jira", { token: "secret" });
    expect(wrapper.emitted("saved")).toHaveLength(1);
    wrapper.unmount();
  });

  it("loads, edits, retries, and deletes private connectors", async () => {
    const edit = shallowMount(PrivateConnectorManagement, {
      props: { connectorId: "private", label: "Private", action: "edit" },
    });
    await flushPromises();
    expect(edit.findComponent(CatalogEditor).exists()).toBe(true);
    edit.findComponent(CatalogEditor).vm.$emit("saved", "Updated");
    expect(edit.emitted("saved")).toEqual([["Updated"]]);
    edit.findComponent(CatalogEditor).vm.$emit("close");
    expect(edit.emitted("close")).toHaveLength(1);

    const remove = shallowMount(PrivateConnectorManagement, {
      props: { connectorId: "private", label: "Private", action: "delete" },
    });
    await flushPromises();
    remove.findComponent(DeleteConfirmation).vm.$emit("close");
    expect(remove.emitted("close")).toHaveLength(1);
    remove.findComponent(DeleteConfirmation).vm.$emit("confirm");
    await flushPromises();
    expect(api.deletePrivate).toHaveBeenCalledWith("jira", 3);
    expect(remove.emitted("saved")).toEqual([["Private MCP deleted."]]);
    expect(remove.emitted("close")).toHaveLength(2);

    api.getPrivate.mockRejectedValueOnce(new Error("offline"));
    const failed = mount(PrivateConnectorManagement, {
      props: { connectorId: "missing", label: "Missing", action: "edit" },
    });
    await flushPromises();
    expect(failed.text()).toContain("Request failed");
    await failed.get("button").trigger("click");
    failed.findComponent({ name: "ModalDialog" }).vm.$emit("close");
    expect(failed.emitted("close")?.length).toBeGreaterThanOrEqual(1);
  });

  it("applies, removes, resets, and submits all connection filters", async () => {
    const update = vi.fn();
    const wrapper = mount(ConnectionFilters, {
      props: {
        filters: { q: "jira", tag: "engineering", type: "unknown", status: "connected" },
        options: list.options,
        count: 1,
        total: 3,
        loading: false,
        query: "jira",
        "onUpdate:query": update,
      },
    });
    expect(wrapper.findAll(".applied-filter")).toHaveLength(4);
    expect(wrapper.text()).toContain("of 3");
    await wrapper.get("form").trigger("submit");
    expect(wrapper.emitted("search")).toEqual([["jira"]]);
    await wrapper.findAll("select")[0]!.setValue("");
    expect(wrapper.emitted("apply")?.at(-1)?.[0]).toMatchObject({ tag: "", q: "jira" });
    await wrapper.get("button[aria-label='Remove filter jira']").trigger("click");
    await wrapper.get(".clear-all").trigger("click");
    expect(wrapper.emitted("apply")?.at(-1)?.[0]).toEqual({ q: "", tag: "", type: "", status: "" });
    await wrapper.setProps({ count: 2, total: 2, loading: true });
    expect(wrapper.text()).toContain("Loading connections");
  });

  it("manages connected personal connection actions", async () => {
    const router = makeRouter();
    await router.isReady();
    const wrapper = mount(ConnectionCard, {
      attachTo: document.body,
      props: { connector: connector as never, selectedTag: "engineering" },
      global: { plugins: [router] },
    });
    expect(wrapper.text()).toContain("Enabled");
    expect(wrapper.get(".tag").attributes("aria-pressed")).toBe("true");
    await wrapper.get(".tag").trigger("click");
    expect(wrapper.emitted("tag")).toEqual([[""]]);

    const details = wrapper.get<HTMLDetailsElement>("details");
    details.element.open = true;
    const action = (label: string) => wrapper.findAll("button").find((button) => button.text().includes(label))!;
    await action("Test connection").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("Connection verified");
    api.test.mockResolvedValueOnce({ ok: false });
    details.element.open = true;
    await action("Test connection").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("could not verify");

    details.element.open = true;
    await action("Disable connection").trigger("click");
    await flushPromises();
    expect(api.setEnabled).toHaveBeenCalledWith("jira", false);

    details.element.open = true;
    await action("Remove credentials").trigger("click");
    await wrapper.findAll("button").at(-1)!.trigger("click");
    await flushPromises();
    expect(api.remove).toHaveBeenCalledWith("jira");
    wrapper.unmount();
  });

  it("covers unavailable, reconnect, anonymous, and private connection modes", async () => {
    const router = makeRouter();
    await router.isReady();
    const unavailable = mount(ConnectionCard, {
      props: { connector: { ...connector, globally_enabled: false, status: "disconnected" } as never, selectedTag: "" },
      global: { plugins: [router] },
    });
    expect(unavailable.text()).toContain("Unavailable");

    const reconnect = mount(ConnectionCard, {
      props: { connector: { ...connector, status: "reconnect" } as never, selectedTag: "" },
      global: { plugins: [router] },
    });
    expect(reconnect.text()).toContain("New credentials required");
    await reconnect.get(".button-primary").trigger("click");
    expect(reconnect.findComponent(ManagedCredentialDialog).exists()).toBe(true);
    reconnect.findComponent(ManagedCredentialDialog).vm.$emit("close");

    const privateConnector = { ...connector, credential_mode: "anonymous", authentication_method: null, private_connector: true, enabled: false };
    const anonymous = mount(ConnectionCard, {
      props: { connector: privateConnector as never, selectedTag: "" },
      global: { plugins: [router] },
    });
    expect(anonymous.text()).toContain("No user authentication");
    const details = anonymous.get<HTMLDetailsElement>("details");
    details.element.open = true;
    const buttons = anonymous.findAll("button");
    await buttons.find((button) => button.text() === "Test connection")!.trigger("click");
    await flushPromises();
    expect(api.testPrivate).toHaveBeenCalled();
    details.element.open = true;
    await buttons.find((button) => button.text().includes("Edit private"))!.trigger("click");
    expect(anonymous.emitted("manage")).toEqual([["edit"]]);
    details.element.open = true;
    await buttons.find((button) => button.text().includes("Delete private"))!.trigger("click");
    expect(anonymous.emitted("manage")?.at(-1)).toEqual(["delete"]);

    const managedToken = mount(ConnectionCard, {
      props: {
        connector: { ...connector, authentication_method: null, status: "reconnect", active_count: 1, description: "", tags: [], icon: "cloud" } as never,
        selectedTag: "",
      },
      global: { plugins: [router] },
    });
    expect(managedToken.text()).toContain("New token required");
    expect(managedToken.text()).toContain("1 active user");
  });

  it("orchestrates connection pages, filters, and private dialogs", async () => {
    const router = makeRouter({ q: "jira", tag: "engineering" });
    await router.isReady();
    const wrapper = shallowMount(ConnectionsPage, { attachTo: document.body, global: { plugins: [router] } });
    await flushPromises();
    expect(api.list).toHaveBeenCalledWith(expect.objectContaining({ q: "jira" }), expect.any(AbortSignal));

    wrapper.findComponent(ConnectionFilters).vm.$emit("update:query", "quick");
    wrapper.findComponent(ConnectionFilters).vm.$emit("search", "quick");
    wrapper.findComponent(ConnectionFilters).vm.$emit("apply", { q: " new ", tag: "", type: "", status: "" });
    await flushPromises();
    expect(router.currentRoute.value.query.q).toBe("new");
    wrapper.findComponent(ConnectionCard).vm.$emit("changed", "Saved");
    wrapper.findComponent(ConnectionCard).vm.$emit("tag", "ops");
    await flushPromises();

    wrapper.get<HTMLButtonElement>("button").element.focus();
    await wrapper.get("button").trigger("click");
    expect(wrapper.findComponent(CatalogEditor).exists()).toBe(true);
    wrapper.findComponent(CatalogEditor).vm.$emit("saved", "Created");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({});
    await nextTick();
    wrapper.findComponent(CatalogEditor).vm.$emit("close");
    await nextTick();
    expect(document.activeElement).toBe(wrapper.get("button").element);

    wrapper.findComponent(ConnectionCard).vm.$emit("manage", "edit");
    await nextTick();
    expect(wrapper.findComponent(PrivateConnectorManagement).exists()).toBe(true);
    wrapper.findComponent(PrivateConnectorManagement).vm.$emit("saved", "Updated");
    wrapper.findComponent(PrivateConnectorManagement).vm.$emit("close");

    wrapper.findComponent(ConnectionCard).vm.$emit("manage", "delete");
    await nextTick();
    wrapper.findComponent(PrivateConnectorManagement).vm.$emit("saved", "Deleted");
    wrapper.findComponent(PrivateConnectorManagement).vm.$emit("close");
    await nextTick();
    expect(document.activeElement).toBe(wrapper.get("button").element);
  });

  it("renders empty and failed connection directories", async () => {
    const router = makeRouter();
    await router.isReady();
    api.list.mockResolvedValueOnce({ ...list, items: [], total: 1 });
    const filtered = shallowMount(ConnectionsPage, { global: { plugins: [router] } });
    await flushPromises();
    expect(filtered.text()).toContain("No MCPs match your filters");

    api.list.mockResolvedValueOnce({ ...list, items: [], total: 0 });
    const empty = shallowMount(ConnectionsPage, { global: { plugins: [router] } });
    await flushPromises();
    expect(empty.text()).toContain("No MCPs available");

    api.list.mockRejectedValueOnce(new Error("offline"));
    const failed = mount(ConnectionsPage, { global: { plugins: [router] } });
    await flushPromises();
    expect(failed.text()).toContain("Request failed");
    await failed.findAll("button").at(-1)!.trigger("click");
    await flushPromises();
  });
});
