import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import CredentialFields from "../../../src/credentials/CredentialFields.vue";
import { blankCredentials, MAX_CREDENTIAL_FILE_BYTES } from "../../../src/credentials/credentialInput";

describe("CredentialFields", () => {
  it("updates bearer and OAuth text credentials immutably", async () => {
    const update = vi.fn();
    const bearer = mount(CredentialFields, {
      props: { method: "bearer", modelValue: blankCredentials(), "onUpdate:modelValue": update },
    });
    await bearer.get("input").setValue("token");
    expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ token: "token" }));

    const oauth = mount(CredentialFields, {
      props: { method: "oauth", modelValue: blankCredentials(), "onUpdate:modelValue": update },
    });
    const inputs = oauth.findAll("input");
    await inputs[0]!.setValue("client");
    await inputs[1]!.setValue("secret");
    expect(update).toHaveBeenCalledWith(expect.objectContaining({ client_id: "client" }));
    expect(update).toHaveBeenCalledWith(expect.objectContaining({ client_secret: "secret" }));
  });

  it("accepts valid PEM files and clears an empty selection", async () => {
    const update = vi.fn();
    const wrapper = mount(CredentialFields, {
      props: { method: "mtls", modelValue: blankCredentials(), "onUpdate:modelValue": update },
    });
    const input = wrapper.findAll<HTMLInputElement>("input")[0]!;
    const file = new File(["certificate"], "cert.pem");
    Object.defineProperty(input.element, "files", { configurable: true, value: [file] });
    await input.trigger("change");
    expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ certificate: file }));

    Object.defineProperty(input.element, "files", { configurable: true, value: [] });
    await input.trigger("change");
    expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ certificate: null }));
  });

  it("rejects empty and oversized files", async () => {
    const update = vi.fn();
    const wrapper = mount(CredentialFields, {
      props: { method: "mtls", modelValue: blankCredentials(), "onUpdate:modelValue": update },
    });
    const input = wrapper.findAll<HTMLInputElement>("input")[1]!;
    const reportValidity = vi.spyOn(input.element, "reportValidity").mockReturnValue(false);

    for (const file of [new File([], "empty.pem"), new File(["x".repeat(MAX_CREDENTIAL_FILE_BYTES + 1)], "large.pem")]) {
      Object.defineProperty(input.element, "files", { configurable: true, value: [file] });
      await input.trigger("change");
      expect(input.element.validationMessage).toContain("16 KiB");
      expect(update).toHaveBeenLastCalledWith(expect.objectContaining({ private_key: null }));
    }
    expect(reportValidity).toHaveBeenCalledTimes(2);
  });
});
