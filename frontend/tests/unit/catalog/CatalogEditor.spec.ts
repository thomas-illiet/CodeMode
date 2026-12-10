import { flushPromises, mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  createDraft: vi.fn(),
  updateDraft: vi.fn(),
  createPrivate: vi.fn(),
  updatePrivate: vi.fn(),
  isReset: vi.fn(),
  errorField: vi.fn(),
}));

vi.mock("../../../src/api/client", () => ({
  adminApi: { createDraft: api.createDraft, updateDraft: api.updateDraft },
  privateConnectorsApi: { create: api.createPrivate, update: api.updatePrivate },
  isCatalogAccessResetRequired: api.isReset,
  catalogEndpointErrorField: api.errorField,
  failureMessage: (error: unknown) => error instanceof Error ? error.message : "Request failed",
}));

import CatalogEditor from "../../../src/catalog/CatalogEditor.vue";

const profile = {
  id: "jira-profile",
  label: "Jira deployment",
  namespace: "jira",
  description: "Approved Jira",
  tags: ["engineering"],
  allowed_tools: [{ name: "get_issue" }],
  credential_mode: "configured",
  endpoint: "https://jira.example/mcp",
  outbound_header: null,
  tls_material: false,
};

const draft = {
  id: "jira",
  profile_id: "jira-profile",
  namespace: "jira",
  revision: 3,
  label: "Jira",
  description: "Tickets",
  tags: ["engineering"],
  allowed_tools: [{ name: "get_issue" }],
  enabled: true,
  archived: false,
  endpoint: "https://jira.example/mcp",
  icon: null,
  authentication: null,
};

async function completeNewWizard(wrapper: ReturnType<typeof mount>) {
  const form = wrapper.get("form");
  await form.trigger("submit");
  await nextTick();
  await form.trigger("submit");
  await nextTick();
  await form.trigger("submit");
  await nextTick();
  expect(wrapper.text()).toContain("Review this MCP");
  await form.trigger("submit");
  await flushPromises();
}

describe("CatalogEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.createDraft.mockResolvedValue(draft);
    api.updateDraft.mockResolvedValue(draft);
    api.createPrivate.mockResolvedValue(draft);
    api.updatePrivate.mockResolvedValue(draft);
    api.isReset.mockReturnValue(false);
    api.errorField.mockReturnValue(undefined);
  });

  it("creates a shared MCP through all wizard steps", async () => {
    const wrapper = mount(CatalogEditor, { props: { profiles: [profile] as never } });
    const endpoint = wrapper.get<HTMLInputElement>("input[type='url']");
    await endpoint.setValue(profile.endpoint);
    const textInputs = wrapper.findAll<HTMLInputElement>("input:not([type='url']):not([type='checkbox']):not([type='radio']):not([type='file'])");
    await textInputs.find((input) => input.attributes("placeholder") === "jira-finance")!.setValue("jira");
    const identifiers = textInputs.filter((input) => input.attributes("placeholder") === "jira-finance");
    await identifiers[0]!.setValue("jira");
    await identifiers[1]!.setValue("jira");
    const display = textInputs.find((input) => input.attributes("maxlength") === "80")!;
    await display.setValue("Jira");
    const textareas = wrapper.findAll("textarea");
    await textareas[0]!.setValue(" Ticket workspace ");
    await textareas[1]!.setValue(" engineering\n support ");
    wrapper.findComponent({ name: "CatalogIconPicker" }).vm.$emit("update:modelValue", "cloud");
    wrapper.findComponent({ name: "CatalogAuthenticationFields" }).vm.$emit("update:method", "deployment");
    wrapper.findComponent({ name: "CatalogAuthenticationFields" }).vm.$emit("update:scope", "shared");
    await nextTick();

    await wrapper.get("form").trigger("submit");
    await nextTick();
    await wrapper.findAll("button").find((button) => button.text() === "Back")!.trigger("click");
    await nextTick();

    await completeNewWizard(wrapper);

    expect(api.createDraft).toHaveBeenCalledWith(expect.objectContaining({
      connector_id: "jira",
      namespace: "jira",
      endpoint: profile.endpoint,
      allowed_tools: [{ name: "get_issue" }],
    }));
    expect(wrapper.emitted("saved")).toEqual([["MCP added."]]);
    expect(wrapper.emitted("close")).toHaveLength(1);
  });

  it("creates a private MCP without deployment authentication", async () => {
    const wrapper = mount(CatalogEditor, { props: { privateMode: true } });
    await wrapper.get<HTMLInputElement>("input[type='url']").setValue("https://private.example/mcp");
    await wrapper.findAll<HTMLInputElement>("input").find((input) => input.attributes("maxlength") === "80")!.setValue("Private");
    await wrapper.findAll("button").find((button) => button.text().includes("Add selector"))!.trigger("click");
    await wrapper.get<HTMLInputElement>(".selector-row input").setValue("get_private");

    await completeNewWizard(wrapper);

    expect(api.createPrivate).toHaveBeenCalledWith(expect.objectContaining({
      endpoint: "https://private.example/mcp",
      allowed_tools: [{ name: "get_private" }],
    }));
    expect(wrapper.emitted("saved")).toEqual([["Private MCP added."]]);
  });

  it("requires reset confirmation before editing identity and access", async () => {
    const wrapper = mount(CatalogEditor, { props: { draft: draft as never, profiles: [profile] as never } });
    const portalId = wrapper.get<HTMLInputElement>("input[placeholder='jira-finance']");
    await portalId.setValue("jira-renamed");
    await wrapper.findAll<HTMLInputElement>("input[type='checkbox']")[0]!.setValue(false);
    await wrapper.get("form").trigger("submit");
    expect(wrapper.text()).toContain("Confirm the access reset");
    expect(api.updateDraft).not.toHaveBeenCalled();

    const reset = wrapper.get<HTMLInputElement>("input[type='checkbox'][required]");
    await reset.setValue(true);
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(api.updateDraft).toHaveBeenCalledWith("jira", expect.objectContaining({
      new_connector_id: "jira-renamed",
      reset_access: true,
      expected_revision: 3,
    }));
    expect(wrapper.emitted("saved")).toEqual([["MCP updated."]]);
  });

  it("uses an injected updater for owner-managed private MCPs", async () => {
    const update = vi.fn().mockResolvedValue(draft);
    const wrapper = mount(CatalogEditor, {
      props: { draft: { ...draft, profile_id: "" } as never, privateMode: true, updatePrivate: update },
    });
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(update).toHaveBeenCalledWith("jira", expect.objectContaining({ expected_revision: 3 }));
    expect(wrapper.emitted("saved")).toEqual([["Private MCP updated."]]);
  });

  it("focuses endpoint/profile failures and handles server reset conflicts", async () => {
    api.createDraft.mockRejectedValueOnce(new Error("Invalid endpoint"));
    api.errorField.mockReturnValueOnce("endpoint");
    const wrapper = mount(CatalogEditor, { attachTo: document.body, props: { profiles: [profile] as never } });
    await wrapper.get<HTMLInputElement>("input[type='url']").setValue(profile.endpoint);
    await wrapper.findAll<HTMLInputElement>("input").find((input) => input.attributes("maxlength") === "80")!.setValue("Jira");
    const identifiers = wrapper.findAll<HTMLInputElement>("input[placeholder='jira-finance']");
    await identifiers[0]!.setValue("jira");
    await identifiers[1]!.setValue("jira");
    await completeNewWizard(wrapper);
    expect(wrapper.text()).toContain("Invalid endpoint");

    api.updateDraft.mockRejectedValueOnce(new Error("Reset required"));
    api.isReset.mockReturnValueOnce(true);
    const edited = mount(CatalogEditor, { props: { draft: draft as never, profiles: [profile] as never } });
    await edited.get("form").trigger("submit");
    await flushPromises();
    expect(edited.text()).toContain("Reset existing access");
    wrapper.unmount();
  });
});
