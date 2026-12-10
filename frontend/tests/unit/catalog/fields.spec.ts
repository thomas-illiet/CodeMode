import { mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { describe, expect, it, vi } from "vitest";
import type { CatalogProfile } from "../../../src/api/client";
import AllowlistEditor from "../../../src/catalog/AllowlistEditor.vue";
import CatalogAuthenticationFields from "../../../src/catalog/CatalogAuthenticationFields.vue";
import CatalogEndpointField from "../../../src/catalog/CatalogEndpointField.vue";
import CatalogIconPicker from "../../../src/catalog/CatalogIconPicker.vue";

const profile = (id: string, endpoint = "https://mcp.example/api") => ({
  id,
  label: `Profile ${id}`,
  endpoint,
  allowed_tools: [],
}) as unknown as CatalogProfile;

describe("catalog form fields", () => {
  it("edits every allowlist selector shape", async () => {
    const update = vi.fn();
    const wrapper = mount(AllowlistEditor, {
      props: {
        modelValue: [{ name: "tool" }, { names: ["one", "two"] }, { regex: "^get_" }, { name: "named" }],
        "onUpdate:modelValue": update,
      },
    });
    expect(wrapper.findAll(".selector-row")).toHaveLength(4);
    const selects = wrapper.findAll("select");
    await selects[0]!.setValue("names");
    expect(update).toHaveBeenLastCalledWith(expect.arrayContaining([{ names: [""] }]));
    await selects[0]!.setValue("invalid");
    await selects[1]!.setValue("regex");
    expect(update).toHaveBeenLastCalledWith(expect.arrayContaining([{ regex: "" }]));

    const inputs = wrapper.findAll("input");
    await inputs[0]!.setValue(" first, second ");
    expect(update).toHaveBeenLastCalledWith(expect.arrayContaining([{ names: ["first", "second"] }]));
    await inputs[3]!.setValue(" renamed ");
    const selectors = update.mock.calls.at(-1)?.[0] as unknown[];
    expect(selectors).toContainEqual({ name: "renamed" });
    expect(selectors.every((selector) => typeof selector === "object")).toBe(true);
    await wrapper.findAll("button").at(-1)!.trigger("click");
    expect(wrapper.findAll(".selector-row")).toHaveLength(5);
    await wrapper.get("button[aria-label='Remove selector 1']").trigger("click");
    expect(wrapper.findAll(".selector-row")).toHaveLength(4);
  });

  it("renders deployment selection, profile errors, and focuses the right control", async () => {
    const profiles = [profile("one"), profile("two")];
    const wrapper = mount(CatalogAuthenticationFields, {
      attachTo: document.body,
      props: {
        matchingProfiles: profiles,
        method: "deployment",
        scope: "shared",
        profileId: "",
        endpointKind: "token",
        oauthEndpoint: "",
        oauthScope: "",
        profileError: "Choose a profile",
      },
    });
    expect(wrapper.text()).toContain("Connection profile");
    expect(wrapper.text()).toContain("Choose a profile");
    (wrapper.vm as unknown as { focus: () => void }).focus();
    expect(document.activeElement).toBe(wrapper.findAll("select")[1]!.element);
    await wrapper.findAll("select")[1]!.setValue("two");
    await wrapper.findAll("select")[0]!.setValue("bearer");
    expect(wrapper.emitted("update:method")?.at(-1)).toEqual(["bearer"]);
    expect(wrapper.emitted("update:profileId")?.at(-1)).toEqual(["two"]);

    await wrapper.setProps({ matchingProfiles: [profiles[0]!] });
    expect(wrapper.text()).not.toContain("Connection profile");
    (wrapper.vm as unknown as { focus: () => void }).focus();
    expect(document.activeElement).toBe(wrapper.find("select").element);
    wrapper.unmount();
  });

  it("renders shared, private, managed, and OAuth authentication controls", async () => {
    const wrapper = mount(CatalogAuthenticationFields, {
      props: {
        matchingProfiles: [],
        method: "bearer",
        scope: "shared",
        profileId: "",
        endpointKind: "token",
        oauthEndpoint: "",
        oauthScope: "",
      },
    });
    expect(wrapper.text()).toContain("Who supplies the credentials");
    await wrapper.findAll("input[type='radio']")[1]!.setValue();
    expect(wrapper.emitted("update:scope")?.at(-1)).toEqual(["personal"]);

    await wrapper.setProps({ method: "oauth", endpointKind: "discovery" });
    expect(wrapper.text()).toContain("Well-known configuration URL");
    expect(wrapper.find("input[type='url']").attributes("placeholder")).toContain("well-known");
    await wrapper.findAll("select").at(-1)!.setValue("token");
    await wrapper.get("input[type='url']").setValue("https://identity.example/token");
    await wrapper.findAll("input").at(-1)!.setValue("mcp:read");
    expect(wrapper.emitted("update:endpointKind")?.at(-1)).toEqual(["token"]);
    expect(wrapper.emitted("update:oauthEndpoint")?.at(-1)).toEqual(["https://identity.example/token"]);
    expect(wrapper.emitted("update:oauthScope")?.at(-1)).toEqual(["mcp:read"]);

    await wrapper.setProps({ privateMode: true, managedByAdmin: false });
    expect(wrapper.text()).toContain("after saving");
    await wrapper.setProps({ managedByAdmin: true });
    expect(wrapper.text()).toContain("owner manages");
    await wrapper.setProps({ method: "none", editing: true });
    expect(wrapper.text()).not.toContain("OAuth endpoint");
  });

  it("deduplicates endpoint suggestions and rejects the portal origin", async () => {
    const endpoint = `${window.location.protocol}//${window.location.host}/`;
    const update = vi.fn();
    const wrapper = mount(CatalogEndpointField, {
      attachTo: document.body,
      props: {
        profiles: [profile("one"), profile("two"), profile("three", "https://other.example/mcp")],
        endpoint,
        "onUpdate:endpoint": update,
      },
    });
    await nextTick();
    expect(wrapper.findAll("datalist option")).toHaveLength(2);
    expect(wrapper.text()).toContain("portal URL");
    expect(wrapper.get("input").attributes("aria-invalid")).toBe("true");
    expect(wrapper.get<HTMLInputElement>("input").element.validationMessage).toContain("portal URL");

    await wrapper.setProps({ endpoint: `${endpoint}mcp`, error: "Server rejected" });
    expect(wrapper.text()).toContain("Server rejected");
    await wrapper.setProps({ endpoint: "not a URL", error: undefined });
    expect(wrapper.find(".feedback").exists()).toBe(false);
    (wrapper.vm as unknown as { focus: () => void }).focus();
    expect(document.activeElement).toBe(wrapper.get("input").element);
    wrapper.unmount();
  });

  it("searches, selects, navigates, and dismisses icon choices", async () => {
    const update = vi.fn();
    const wrapper = mount(CatalogIconPicker, {
      attachTo: document.body,
      props: { modelValue: null, "onUpdate:modelValue": update },
    });
    const trigger = wrapper.get<HTMLButtonElement>(".icon-trigger");
    await trigger.trigger("click");
    expect(trigger.attributes("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(wrapper.get("input[type='search']").element);

    const search = wrapper.get<HTMLInputElement>("input[type='search']");
    await search.setValue("depot branche");
    expect(wrapper.findAll(".icon-option")).toHaveLength(1);
    await search.setValue("does-not-exist");
    expect(wrapper.text()).toContain("No icons match");
    await search.setValue("");

    const options = wrapper.findAll<HTMLButtonElement>(".icon-option");
    options[0]!.element.focus();
    await options[0]!.trigger("keydown", { key: "ArrowDown" });
    expect(document.activeElement).toBe(options[1]!.element);
    await options[0]!.trigger("keydown", { key: "ArrowUp" });
    expect(document.activeElement).toBe(options.at(-1)!.element);
    await options[0]!.trigger("keydown", { key: "End" });
    await options[0]!.trigger("keydown", { key: "Home" });

    await options[1]!.trigger("click");
    expect(update).toHaveBeenCalled();
    expect(trigger.attributes("aria-expanded")).toBe("false");

    await trigger.trigger("click");
    await wrapper.get("fieldset").trigger("keydown", { key: "Escape" });
    expect(trigger.attributes("aria-expanded")).toBe("false");
    await trigger.trigger("click");
    document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    await nextTick();
    expect(trigger.attributes("aria-expanded")).toBe("false");
    wrapper.unmount();
  });
});
