import { mount } from "@vue/test-utils";
import { defineComponent, h, nextTick, shallowRef } from "vue";
import { describe, expect, it } from "vitest";
import type { CatalogDraft, CatalogProfile } from "../../../src/api/client";
import { useCatalogConnectionForm } from "../../../src/catalog/useCatalogConnectionForm";

const profile = {
  id: "jira",
  label: "Jira deployment",
  endpoint: "https://jira.example/mcp",
  allowed_tools: [],
} as unknown as CatalogProfile;

function mountForm(options: {
  draft?: CatalogDraft;
  privateMode?: boolean;
  endpoint?: string;
  connectorId?: string;
  profiles?: CatalogProfile[];
} = {}) {
  const endpoint = shallowRef(options.endpoint ?? profile.endpoint);
  const connectorId = shallowRef(options.connectorId ?? options.draft?.id ?? "jira");
  const profiles = shallowRef(options.profiles ?? [profile]);
  let form!: ReturnType<typeof useCatalogConnectionForm>;
  const wrapper = mount(defineComponent({
    setup() {
      form = useCatalogConnectionForm({
        draft: options.draft,
        privateMode: options.privateMode,
        endpoint: () => endpoint.value,
        connectorId: () => connectorId.value,
        profiles: () => profiles.value,
      });
      return () => h("div");
    },
  }));
  return {
    form,
    wrapper,
    setEndpoint(value: string) { endpoint.value = value; },
    setConnectorId(value: string) { connectorId.value = value; },
    setProfiles(value: CatalogProfile[]) { profiles.value = value; },
  };
}

describe("useCatalogConnectionForm", () => {
  it("selects a matching deployment profile for new shared connectors", () => {
    const { form, wrapper } = mountForm();

    expect(form.auth.method).toBe("deployment");
    expect(form.matchingProfile.value).toBe(profile);
    expect(form.connection.value).toEqual({
      endpoint: profile.endpoint,
      use_deployment_profile: true,
      profile_id: "jira",
    });
    expect(form.authSummary.value).toBe("Jira deployment");
    expect(form.scopeSummary.value).toBe("Shared by the organization");
    expect(form.effectiveMethod.value).toBeNull();
    expect(form.authentication.value).toBeUndefined();
    wrapper.unmount();
  });

  it("builds personal OAuth policies with token or discovery endpoints", async () => {
    const { form, wrapper } = mountForm({ privateMode: true });
    form.auth.method = "oauth";
    form.auth.scope = "shared";
    form.auth.oauthEndpoint = " https://id.example/token ";
    form.auth.oauthScope = " read write ";

    expect(form.authentication.value).toEqual({
      method: "oauth",
      scope: "personal",
      token_url: "https://id.example/token",
      oauth_scope: "read write",
    });
    expect(form.authSummary.value).toBe("OAuth client credentials");
    expect(form.sharedAuthentication.value).toBe(false);

    form.auth.endpointKind = "discovery";
    form.auth.oauthScope = " ";
    await nextTick();
    expect(form.authentication.value).toEqual({
      method: "oauth",
      scope: "personal",
      discovery_url: "https://id.example/token",
    });
    wrapper.unmount();
  });

  it("tracks edited connector identity and access resets", async () => {
    const draft = {
      id: "jira",
      profile_id: "jira",
      endpoint: profile.endpoint,
      authentication: null,
    } as unknown as CatalogDraft;
    const harness = mountForm({ draft });
    const { form } = harness;

    expect(form.connectionChanged.value).toBe(false);
    expect(form.connectorIdChanged.value).toBe(false);
    harness.setConnectorId("jira-new");
    harness.setEndpoint("https://other.example/mcp");
    form.auth.method = "bearer";
    form.auth.scope = "shared";
    form.credentials.value.token = "secret";
    await nextTick();

    expect(form.connectionChanged.value).toBe(true);
    expect(form.connectorIdChanged.value).toBe(true);
    expect(form.requiresReset.value).toBe(true);
    expect(form.showSharedCredentials.value).toBe(true);
    expect(form.credentials.value.token).toBe("");

    form.confirmReset.value = true;
    const version = form.credentialVersion.value;
    form.requestResetConfirmation();
    expect(form.confirmReset.value).toBe(false);
    expect(form.credentialVersion.value).toBeGreaterThan(version);
    harness.wrapper.unmount();
  });

  it("updates profile selection and clears replacement credentials", async () => {
    const second = { ...profile, id: "jira-alt", label: "Alternate" } as CatalogProfile;
    const { form, wrapper, setProfiles } = mountForm({ profiles: [profile, second] });
    form.auth.profileId = "jira-alt";
    expect(form.matchingProfile.value).toBe(second);

    setProfiles([profile]);
    form.auth.profileId = "missing";
    await nextTick();
    expect(form.auth.profileId).toBe("");

    form.auth.method = "bearer";
    form.auth.scope = "shared";
    form.credentials.value.token = "secret";
    form.replaceCredentials.value = true;
    await nextTick();
    expect(form.credentials.value.token).toBe("");
    wrapper.unmount();
  });
});
