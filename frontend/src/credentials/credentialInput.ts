import type { CredentialInput, WebAuthPolicy } from "../api/client";

export type AuthenticationMethod = WebAuthPolicy["method"];
export type CredentialFile = "certificate" | "private_key" | "ca_certificate";

export interface CredentialDraft {
  token: string;
  client_id: string;
  client_secret: string;
  certificate: File | null;
  private_key: File | null;
  ca_certificate: File | null;
}

export const MAX_CREDENTIAL_FILE_BYTES = 16 * 1024;

const METHOD_LABELS: Record<AuthenticationMethod, string> = {
  bearer: "Bearer token",
  oauth: "OAuth client credentials",
  mtls: "Mutual TLS (mTLS)",
};

/** Returns the user-facing label for an authentication method. */
export function authenticationLabel(method: AuthenticationMethod): string {
  return METHOD_LABELS[method];
}

/** Creates an empty credential model for an authentication method. */
export function blankCredentials(): CredentialDraft {
  return { token: "", client_id: "", client_secret: "", certificate: null, private_key: null, ca_certificate: null };
}

/** Serializes credential inputs into the API payload for their authentication method. */
export async function serializeCredentials(method: AuthenticationMethod, value: CredentialDraft): Promise<CredentialInput> {
  if (method === "bearer") return { token: value.token.trim() };
  if (method === "oauth") return { client_id: value.client_id.trim(), client_secret: value.client_secret };

  const [certificate, privateKey, authority] = await Promise.all([
    value.certificate?.text(), value.private_key?.text(), value.ca_certificate?.text(),
  ]);
  return { certificate, private_key: privateKey, ...(authority ? { ca_certificate: authority } : {}) };
}
