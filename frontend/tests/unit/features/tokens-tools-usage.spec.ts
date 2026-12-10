import { flushPromises, mount, shallowMount } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { nextTick } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createToken: vi.fn(),
  listTokens: vi.fn(),
  revokeToken: vi.fn(),
  listTools: vi.fn(),
  usage: vi.fn(),
}));

vi.mock("../../../src/api/client", () => ({
  tokensApi: { create: api.createToken, list: api.listTokens, revoke: api.revokeToken },
  connectionsApi: { tools: api.listTools },
  usageApi: { get: api.usage },
  failureMessage: () => "Request failed",
}));

import OpenCodeConfig from "../../../src/tokens/OpenCodeConfig.vue";
import TokenCreate from "../../../src/tokens/TokenCreate.vue";
import TokenList from "../../../src/tokens/TokenList.vue";
import TokensPage from "../../../src/tokens/TokensPage.vue";
import ToolCard from "../../../src/tools/ToolCard.vue";
import ToolSearch from "../../../src/tools/ToolSearch.vue";
import ToolSection from "../../../src/tools/ToolSection.vue";
import ToolsPage from "../../../src/tools/ToolsPage.vue";
import UsageDashboard from "../../../src/usage/UsageDashboard.vue";
import UsageTrend from "../../../src/usage/UsageTrend.vue";

function makeRouter(query: Record<string, string> = {}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/connections", name: "connections", component: { template: "<div />" } },
      { path: "/tools", name: "tools", component: { template: "<div />" } },
    ],
  });
  void router.push({ name: "tools", query });
  return router;
}

const activeToken = {
  id: "active",
  label: "Active token",
  expires_at: "2999-01-01T00:00:00Z",
  revoked_at: null,
};

const tool = {
  discovery_id: "available-jira-get-issue",
  name: "jira___get_issue",
  description: "Read an issue",
  status: "available",
  exclusion_reasons: [],
  redacted: false,
  input_schema: { text: "{}", truncated: true },
  output_schema: { text: "{}", truncated: true },
};

const excludedTool = {
  discovery_id: "excluded-jira-list-users",
  name: "jira___list_users",
  description: "List directory users",
  status: "excluded",
  exclusion_reasons: ["not_allowlisted", "invalid_metadata"],
  redacted: true,
  input_schema: null,
  output_schema: null,
};

const toolsResult = {
  status: "ready",
  connector: { label: "Jira", description: "Tickets" },
  query: "",
  items: [tool],
  total: 1,
  available_total: 1,
  excluded_total: 1,
  page: 1,
  page_count: 2,
};

const excludedToolsResult = {
  ...toolsResult,
  items: [excludedTool],
  total: 1,
};

const allToolsResult = {
  ...toolsResult,
  items: [tool, excludedTool],
  total: 2,
};

const usageReport = {
  updated_at: new Date(Date.now() - 180_000).toISOString(),
  totals: {
    calls: 10,
    successes: 8,
    success_rate: 0.8,
    average_duration_ms: 12,
    errors: 1,
    timeouts: 1,
    cancellations: 0,
    pending_admissions: 2,
  },
  series: [
    { day: "2026-01-01", calls: 0 },
    { day: "2026-01-02", calls: 10 },
  ],
};

describe("token, tool, and usage features", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.createToken.mockResolvedValue({ id: "new", token: "secret", label: "Client" });
    api.listTokens.mockResolvedValue({
      items: [activeToken],
      mcp_url: "https://mcp.example/mcp",
      opencode_v1: "v1 config",
      opencode_v2: "v2 config",
    });
    api.revokeToken.mockResolvedValue(undefined);
    api.listTools.mockResolvedValue(toolsResult);
    api.usage.mockResolvedValue(usageReport);
  });

  afterEach(() => vi.useRealTimers());

  it("switches OpenCode configuration versions", async () => {
    const wrapper = mount(OpenCodeConfig, { props: { v1: "one", v2: "two" } });
    expect(wrapper.text()).toContain("two");
    await wrapper.findAll("button")[1]!.trigger("click");
    expect(wrapper.text()).toContain("one");
    await wrapper.findAll("button")[0]!.trigger("click");
    expect(wrapper.text()).toContain("two");
  });

  it("creates a token, shows it once, and clears it", async () => {
    const wrapper = mount(TokenCreate);
    await wrapper.get("input").setValue("  Client  ");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.createToken).toHaveBeenCalledWith("Client");
    expect(wrapper.text()).toContain("secret");
    expect(wrapper.emitted("created")).toHaveLength(1);
    await wrapper.findAll("button").at(-1)!.trigger("click");
    expect(wrapper.text()).not.toContain("secret");
    wrapper.unmount();
  });

  it("labels token states, cancels, and completes revocation", async () => {
    const items = [
      activeToken,
      { ...activeToken, id: "expired", label: "Expired", expires_at: "2000-01-01T00:00:00Z" },
      { ...activeToken, id: "revoked", label: "Revoked", revoked_at: "2026-01-01T00:00:00Z" },
    ];
    const wrapper = mount(TokenList, { attachTo: document.body, props: { items: items as never } });
    expect(wrapper.text()).toContain("Active");
    expect(wrapper.text()).toContain("Expired");
    expect(wrapper.text()).toContain("Revoked");

    const revoke = wrapper.get("button[aria-label='Revoke Active token']");
    await revoke.trigger("click");
    await wrapper.findAll("button")[1]!.trigger("click");
    expect(document.activeElement).toBe(revoke.element);

    await revoke.trigger("click");
    await wrapper.findAll("button").at(-1)!.trigger("click");
    await flushPromises();
    expect(api.revokeToken).toHaveBeenCalledWith("active");
    expect(wrapper.emitted("changed")).toEqual([["MCP token revoked."]]);
    wrapper.unmount();
    expect(mount(TokenList, { props: { items: [] } }).text()).toContain("No tokens");
  });

  it("loads and refreshes the token workspace", async () => {
    const wrapper = shallowMount(TokensPage);
    await flushPromises();
    expect(api.listTokens).toHaveBeenCalled();
    expect(wrapper.text()).toContain("My MCP tokens");
    wrapper.findComponent(TokenCreate).vm.$emit("created");
    wrapper.findComponent(TokenList).vm.$emit("changed", "Revoked");
    await nextTick();
    expect(api.listTokens).toHaveBeenCalledTimes(3);

    api.listTokens.mockRejectedValueOnce(new Error("offline"));
    const failed = mount(TokensPage);
    await flushPromises();
    expect(failed.text()).toContain("Request failed");
    await failed.get("button").trigger("click");
    await flushPromises();
  });

  it("renders available and excluded tools as read-only cards", async () => {
    const wrapper = mount(ToolCard, { props: { tool: tool as never } });
    expect(wrapper.text()).toContain("Available");
    expect(wrapper.text()).toContain("Preview truncated");
    expect(wrapper.findAll("button")).toHaveLength(0);

    await wrapper.setProps({ tool: excludedTool as never });
    expect(wrapper.text()).toContain("Excluded");
    expect(wrapper.findAll(".tool-reasons li").map((reason) => reason.text())).toEqual([
      "Not in the catalog allowlist",
      "Invalid metadata",
    ]);
    expect(wrapper.text()).toContain("Some metadata was redacted");
    expect(wrapper.text()).toContain("Schema previews are unavailable");
    expect(wrapper.findAll("button")).toHaveLength(0);
  });

  it("describes available and excluded tool sections", async () => {
    const wrapper = mount(ToolSection, {
      props: { status: "available", tools: [tool] as never, total: 4 },
    });
    expect(wrapper.get("h2").text()).toBe("Available tools");
    expect(wrapper.text()).toContain("available automatically");
    expect(wrapper.text()).toContain("4 tools");
    expect(wrapper.findAllComponents(ToolCard)).toHaveLength(1);

    await wrapper.setProps({ status: "excluded", tools: [excludedTool] as never, total: 1 });
    expect(wrapper.get("h2").text()).toBe("Excluded tools");
    expect(wrapper.text()).toContain("cannot be called through Code Mode");
    expect(wrapper.text()).toContain("1 tool");
  });

  it("submits and clears tool searches", async () => {
    const update = vi.fn();
    const updateStatus = vi.fn();
    const wrapper = mount(ToolSearch, {
      attachTo: document.body,
      props: {
        total: 2,
        availableTotal: 1,
        excludedTotal: 1,
        loading: false,
        modelValue: "query",
        status: "available",
        "onUpdate:modelValue": update,
        "onUpdate:status": updateStatus,
      },
    });
    expect(wrapper.text()).toContain("2 matching tools");
    expect(wrapper.get("select").element.value).toBe("available");
    expect(wrapper.get("select").text()).toContain("Available (1)");
    expect(wrapper.get("select").text()).toContain("Excluded (1)");
    expect(wrapper.get("select").text()).toContain("All tools (2)");
    await wrapper.get("select").setValue("excluded");
    expect(updateStatus).toHaveBeenCalledWith("excluded");
    await wrapper.get("input").setValue("updated");
    expect(update).toHaveBeenLastCalledWith("updated");
    await wrapper.get("form").trigger("submit");
    expect(wrapper.emitted("submit")).toHaveLength(1);
    await wrapper.get("button").trigger("click");
    expect(update).toHaveBeenCalledWith("");
    expect(document.activeElement).toBe(wrapper.get("input").element);
    await wrapper.setProps({ total: 3, availableTotal: 2, excludedTotal: 1, loading: true, modelValue: "" });
    expect(wrapper.text()).toContain("Loading tools");
    wrapper.unmount();
  });

  it("defaults to available tools, searches, and paginates with canonical routes", async () => {
    const router = makeRouter({ q: "ticket", page: "2" });
    await router.isReady();
    const wrapper = shallowMount(ToolsPage, {
      props: { connectorId: "jira" },
      global: { plugins: [router] },
    });
    await flushPromises();
    expect(api.listTools).toHaveBeenCalledWith("jira", "ticket", 2, "available", expect.any(AbortSignal));
    const sections = wrapper.findAllComponents(ToolSection);
    expect(sections.map((section) => section.props("status"))).toEqual(["available"]);
    expect(wrapper.findComponent(ToolSearch).props("status")).toBe("available");

    wrapper.findComponent({ name: "Pagination" }).vm.$emit("change", 3);
    await flushPromises();
    expect(router.currentRoute.value.query.page).toBe("3");

    wrapper.findComponent(ToolSearch).vm.$emit("update:modelValue", "new");
    wrapper.findComponent({ name: "Pagination" }).vm.$emit("change", 4);
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ q: "new" });

    api.listTools.mockResolvedValueOnce(excludedToolsResult);
    wrapper.findComponent(ToolSearch).vm.$emit("update:status", "excluded");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ q: "new", status: "excluded" });
    expect(api.listTools).toHaveBeenLastCalledWith("jira", "new", 1, "excluded", expect.any(AbortSignal));
    expect(wrapper.findComponent(ToolSection).props("status")).toBe("excluded");

    api.listTools.mockResolvedValueOnce({ ...excludedToolsResult, query: "owner" });
    wrapper.findComponent(ToolSearch).vm.$emit("update:modelValue", "owner");
    wrapper.findComponent(ToolSearch).vm.$emit("submit");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ q: "owner", status: "excluded" });

    api.listTools.mockResolvedValueOnce({ ...allToolsResult, query: "owner" });
    wrapper.findComponent(ToolSearch).vm.$emit("update:status", "all");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({ q: "owner", status: "all" });
    expect(wrapper.findAllComponents(ToolSection).map((section) => section.props("status"))).toEqual([
      "available",
      "excluded",
    ]);
  });

  it("keeps controls visible without flashing excluded results when returning to available", async () => {
    const router = makeRouter({ status: "excluded", page: "2" });
    await router.isReady();
    api.listTools.mockResolvedValueOnce(excludedToolsResult);
    const wrapper = shallowMount(ToolsPage, {
      props: { connectorId: "jira" },
      global: { plugins: [router] },
    });
    await flushPromises();
    expect(wrapper.findComponent(ToolSection).props("status")).toBe("excluded");

    let resolveAvailable: ((value: typeof toolsResult) => void) | undefined;
    api.listTools.mockReturnValueOnce(new Promise((resolve) => { resolveAvailable = resolve; }));
    wrapper.findComponent(ToolSearch).vm.$emit("update:status", "available");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({});
    expect(api.listTools).toHaveBeenLastCalledWith("jira", "", 1, "available", expect.any(AbortSignal));
    expect(wrapper.findComponent(ToolSearch).props("status")).toBe("available");
    expect(wrapper.findAllComponents(ToolSection)).toHaveLength(0);
    expect(wrapper.findComponent({ name: "LoadingStatus" }).props("label")).toBe("Loading filtered tools…");
    expect(wrapper.findComponent({ name: "Pagination" }).exists()).toBe(false);

    resolveAvailable?.(toolsResult);
    await flushPromises();
    expect(wrapper.findComponent(ToolSection).props("status")).toBe("available");
  });

  it("renders inactive, unavailable, and empty tool states", async () => {
    const router = makeRouter();
    await router.isReady();
    api.listTools.mockResolvedValueOnce({ ...toolsResult, status: "inactive", items: [], total: 0, available_total: 0, excluded_total: 0 });
    const inactive = mount(ToolsPage, { props: { connectorId: "jira" }, global: { plugins: [router] } });
    await flushPromises();
    expect(inactive.text()).toContain("Connection inactive");

    api.listTools.mockResolvedValueOnce({ ...toolsResult, status: "unavailable", items: [], total: 0, available_total: 0, excluded_total: 0 });
    await inactive.setProps({ connectorId: "other" });
    await flushPromises();
    expect(inactive.text()).toContain("Catalog temporarily unavailable");
    const requestCount = api.listTools.mock.calls.length;
    await inactive.get("button").trigger("click");
    await flushPromises();
    expect(api.listTools).toHaveBeenCalledTimes(requestCount + 1);

    api.listTools.mockResolvedValueOnce({ ...toolsResult, status: "ready", items: [], total: 0, available_total: 0, excluded_total: 0, query: "missing" });
    await router.push({ query: { q: "missing" } });
    await flushPromises();
    expect(inactive.text()).toContain("No tools match");

    api.listTools.mockResolvedValueOnce({ ...toolsResult, status: "ready", items: [], total: 0, available_total: 0, excluded_total: 0, query: "" });
    await router.push({ query: {} });
    await flushPromises();
    expect(inactive.text()).toContain("No available tools");

    api.listTools.mockResolvedValueOnce({ ...toolsResult, items: [], total: 0, available_total: 0, excluded_total: 0 });
    await router.push({ query: { status: "excluded" } });
    await flushPromises();
    expect(inactive.text()).toContain("No excluded tools");

    api.listTools.mockResolvedValueOnce({ ...toolsResult, items: [], total: 0, available_total: 0, excluded_total: 0 });
    await router.push({ query: { status: "all" } });
    await flushPromises();
    expect(inactive.text()).toContain("No discoverable tools");

    api.listTools.mockRejectedValueOnce(new Error("offline"));
    await inactive.setProps({ connectorId: "failed" });
    await flushPromises();
    expect(inactive.text()).toContain("Request failed");
    await inactive.get("button").trigger("click");
    await flushPromises();
  });

  it("renders usage trends with and without calls", () => {
    const empty = mount(UsageTrend, { props: { series: [{ day: "2026-01-01", calls: 0 }] as never } });
    expect(empty.text()).toContain("No upstream calls");
    const chart = mount(UsageTrend, { props: { series: usageReport.series as never } });
    expect(chart.get("[role='img']").attributes("aria-label")).toContain("Peak 10 calls");
    expect(chart.findAll(".bar")).toHaveLength(2);
  });

  it("loads, changes periods, and refreshes usage on its timer", async () => {
    vi.useFakeTimers();
    const load = vi.fn().mockResolvedValue(usageReport);
    const wrapper = mount(UsageDashboard, { props: { load, embedded: false, scope: "global" } });
    await flushPromises();
    expect(wrapper.text()).toContain("Global usage");
    expect(wrapper.text()).toContain("80%");
    expect(wrapper.text()).toContain("Ingestion delayed");
    await wrapper.get("select").setValue("7");
    await flushPromises();
    expect(load).toHaveBeenLastCalledWith(7, expect.any(AbortSignal));

    vi.advanceTimersByTime(30_000);
    await flushPromises();
    expect(load.mock.calls.length).toBeGreaterThan(2);

    const calls = load.mock.calls.length;
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    vi.advanceTimersByTime(30_000);
    await flushPromises();
    expect(load).toHaveBeenCalledTimes(calls);
    hidden.mockRestore();
    wrapper.unmount();
  });

  it("renders pending and null usage statistics", async () => {
    const load = vi.fn().mockResolvedValue({
      ...usageReport,
      updated_at: null,
      totals: { ...usageReport.totals, success_rate: null, average_duration_ms: null, pending_admissions: 0 },
      series: [],
    });
    const wrapper = mount(UsageDashboard, { props: { load, embedded: true } });
    await flushPromises();
    expect(wrapper.text()).toContain("Waiting for the first ingestion update");
    expect(wrapper.text()).toContain("—");
    expect(wrapper.text()).not.toContain("Admissions awaiting");
  });

  it("loads personal usage through the default API and retries failures", async () => {
    api.usage.mockRejectedValueOnce(new Error("offline"));
    const wrapper = mount(UsageDashboard);
    await flushPromises();
    expect(api.usage).toHaveBeenCalledWith("self", 30, expect.any(AbortSignal));
    expect(wrapper.text()).toContain("My usage");
    expect(wrapper.text()).toContain("Request failed");
    await wrapper.get("button").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("Upstream calls");
  });
});
