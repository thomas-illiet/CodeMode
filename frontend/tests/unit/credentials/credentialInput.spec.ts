import { describe, expect, it } from "vitest";
import {
  authenticationLabel,
  blankCredentials,
  serializeCredentials,
} from "../../../src/credentials/credentialInput";

describe("credential input", () => {
  it("labels every authentication method", () => {
    expect(authenticationLabel("bearer")).toBe("Bearer token");
    expect(authenticationLabel("oauth")).toBe("OAuth client credentials");
    expect(authenticationLabel("mtls")).toContain("mTLS");
  });

  it("creates isolated empty drafts", () => {
    const first = blankCredentials();
    const second = blankCredentials();
    first.token = "changed";
    expect(second.token).toBe("");
  });

  it("serializes bearer and OAuth credentials", async () => {
    const draft = blankCredentials();
    draft.token = "  secret  ";
    expect(await serializeCredentials("bearer", draft)).toEqual({ token: "secret" });

    draft.client_id = "  client  ";
    draft.client_secret = " secret with spaces ";
    expect(await serializeCredentials("oauth", draft)).toEqual({
      client_id: "client",
      client_secret: " secret with spaces ",
    });
  });

  it("reads mTLS files and omits an empty authority", async () => {
    const draft = blankCredentials();
    draft.certificate = new File(["certificate"], "cert.pem");
    draft.private_key = new File(["key"], "key.pem");
    draft.ca_certificate = new File(["authority"], "ca.pem");

    await expect(serializeCredentials("mtls", draft)).resolves.toEqual({
      certificate: "certificate",
      private_key: "key",
      ca_certificate: "authority",
    });

    draft.ca_certificate = null;
    await expect(serializeCredentials("mtls", draft)).resolves.toEqual({
      certificate: "certificate",
      private_key: "key",
    });
  });
});
