import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import ToolSchemas from "../../../src/tools/ToolSchemas.vue";

const input = { text: '{"title":"Input"}', truncated: false };
const output = { text: '{"title":"Output"}', truncated: true };

describe("tool schemas", () => {
  it("opens and closes both schemas using either summary", async () => {
    const wrapper = mount(ToolSchemas, { props: { inputSchema: input, outputSchema: output } });
    const summaries = wrapper.findAll("summary");
    expect(summaries.map((summary) => summary.text())).toEqual(["Input schema", "Output schema"]);
    expect(wrapper.findAll("details[open]")).toHaveLength(0);

    await summaries[0]!.trigger("click");
    expect(wrapper.findAll("details[open]")).toHaveLength(2);
    expect(wrapper.text()).toContain("Preview truncated.");

    await summaries[1]!.trigger("click");
    expect(wrapper.findAll("details[open]")).toHaveLength(0);
    await summaries[1]!.trigger("click");
    expect(wrapper.findAll("details[open]")).toHaveLength(2);
  });

  it("opens the only available preview and handles missing schemas", async () => {
    const wrapper = mount(ToolSchemas, { props: { inputSchema: null, outputSchema: output } });
    expect(wrapper.get("summary").text()).toBe("Output schema");
    await wrapper.get("summary").trigger("click");
    expect(wrapper.findAll("details[open]")).toHaveLength(1);

    await wrapper.setProps({ outputSchema: null });
    expect(wrapper.find("details").exists()).toBe(false);
    expect(wrapper.text()).toContain("Schema previews are unavailable");
  });
});
