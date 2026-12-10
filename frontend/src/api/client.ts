import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

const client = createClient<paths>({
  baseUrl: "/api/v1",
  credentials: "same-origin",
  cache: "no-store",
  redirect: "error",
  headers: { Accept: "application/json" },
});

export const sessionExpired = new EventTarget();
let csrfToken: string | null = null;

/** Stores the CSRF token returned by the portal for later mutating requests. */
export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

client.use({
  /** Adds the current CSRF token to mutating API requests. */
  onRequest({ request }) {
    if (request.method !== "GET" && csrfToken) request.headers.set("X-CSRF-Token", csrfToken);
    return request;
  },
  /** Refreshes the cached CSRF token from an API response. */
  onResponse({ request, response }) {
    const path = new URL(request.url).pathname;
    const isServiceAccountLogin = request.method === "POST" && path.endsWith("/api/v1/session");
    if (response.status === 401 && !isServiceAccountLogin) sessionExpired.dispatchEvent(new Event("expired"));
    return response;
  },
});

class ApiError extends Error {
  /** Creates an API error with its HTTP status and optional machine-readable code. */
  constructor(readonly status: number, message: string, readonly code?: string) {
    super(message);
    this.name = "ApiError";
  }
}

/** Extracts an API error message from a failed response payload. */
function errorText(status: number, error: unknown): string {
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status < 500 && error && typeof error === "object" && "detail" in error && typeof error.detail === "string") {
    return error.detail;
  }
  if (status === 422) return "Check the form fields and try again.";
  return "Code Mode could not complete the request. Try again.";
}

/** Converts an unknown request failure into a safe user-facing message. */
export function failureMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "The request could not be completed. Check your connection and try again.";
}

/** Reports whether a catalog update requires access to be reset first. */
export function isCatalogAccessResetRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === "catalog_access_reset_required";
}

/** Maps a catalog endpoint validation error to the affected form field. */
export function catalogEndpointErrorField(error: unknown): "endpoint" | "profile" | undefined {
  if (!(error instanceof ApiError) || error.status !== 422) return;
  switch (error.code) {
    case "invalid_mcp_endpoint":
    case "endpoint_origin_not_approved":
    case "portal_url_is_not_mcp":
      return "endpoint";
    case "endpoint_profile_required":
    case "endpoint_profile_not_approved":
    case "endpoint_profile_mismatch":
      return "profile";
  }
  return undefined;
}

type ApiResult<T> = { response: Response; data?: T; error?: unknown };

/** Validates an API result and returns its successful data payload. */
function checkResult(result: ApiResult<unknown>) {
  if (!result.response.ok) {
    const error = result.error;
    const code = error && typeof error === "object" && "code" in error && typeof error.code === "string"
      ? error.code : undefined;
    throw new ApiError(result.response.status, errorText(result.response.status, error), code);
  }
}

/** Executes a read-only API request and validates its response. */
async function read<T>(request: Promise<ApiResult<T>>): Promise<T> {
  const result = await request;
  checkResult(result);
  if (result.data === undefined) throw new ApiError(502, "The service returned an empty response.");
  return result.data;
}

/** Executes an authentication request and validates its response. */
async function authenticate<T>(request: Promise<ApiResult<T>>): Promise<T> {
  const result = await request;
  if (result.response.status === 401) {
    throw new ApiError(401, "The login or password is incorrect.");
  }
  checkResult(result);
  if (result.data === undefined) throw new ApiError(502, "The service returned an empty response.");
  return result.data;
}

/** Executes a mutating API request and validates its response. */
async function mutate(request: Promise<ApiResult<unknown>>): Promise<void> {
  checkResult(await request);
}

export const sessionApi = {
  /** Fetches the current user, login options, and CSRF token. */
  get: (signal?: AbortSignal) => read(client.GET("/session", { signal })),
  /** Starts a service-account session with a login and password. */
  login: (login: string, password: string) => authenticate(client.POST("/session", {
    body: { login, password },
  })),
  /** Ends the current authenticated session. */
  logout: () => mutate(client.DELETE("/session")),
};

type ConnectionsQuery = NonNullable<paths["/connections"]["get"]["parameters"]["query"]>;
type ConnectionPath = { connector_id: string };
/** Builds the API path for a connector connection. */
const connectionPath = (connectorId: string): ConnectionPath => ({ connector_id: connectorId });
export type ConnectionFilters = Required<ConnectionsQuery>;
export type CredentialInput = components["schemas"]["CredentialInput"];
export type WebAuthPolicy = components["schemas"]["WebAuthPolicy"];
type ToolCatalogQuery = NonNullable<paths["/connections/{connector_id}/tools"]["get"]["parameters"]["query"]>;
export type ToolStatusFilter = NonNullable<ToolCatalogQuery["status"]>;

export const connectionsApi = {
  /** Lists the current user’s connections using the requested filters. */
  list: (query: ConnectionsQuery, signal?: AbortSignal) => read(client.GET("/connections", { params: { query }, signal })),
  /** Saves a personal token for one connector. */
  save: (id: string, token: string) => mutate(client.PUT("/connections/{connector_id}/token", {
    params: { path: connectionPath(id) }, body: { token },
  })),
  /** Saves structured credentials for one connector. */
  saveCredentials: (id: string, body: CredentialInput) => mutate(client.PUT("/connections/{connector_id}/credentials", {
    params: { path: connectionPath(id) }, body,
  })),
  /** Enables or disables one user connection. */
  setEnabled: (id: string, enabled: boolean) => mutate(client.PUT("/connections/{connector_id}/state", {
    params: { path: connectionPath(id) }, body: { enabled },
  })),
  /** Removes the current user’s saved access for one connector. */
  remove: (id: string) => mutate(client.DELETE("/connections/{connector_id}/token", {
    params: { path: connectionPath(id) },
  })),
  /** Verifies the current user’s access to one connector. */
  test: (id: string) => read(client.POST("/connections/{connector_id}/test", {
    params: { path: connectionPath(id) },
  })),
  /** Lists a connector’s tools using a query, result page, and explicit status filter. */
  tools: (id: string, q: string, page: number, status: ToolStatusFilter, signal?: AbortSignal) => read(client.GET(
    "/connections/{connector_id}/tools",
    { params: { path: connectionPath(id), query: { q, page, status } }, signal },
  )),
};

export const tokensApi = {
  /** Lists issued MCP tokens and client configuration snippets. */
  list: (signal?: AbortSignal) => read(client.GET("/mcp-tokens", { signal })),
  /** Creates a labeled MCP token whose secret is returned once. */
  create: (label: string) => read(client.POST("/mcp-tokens", { body: { label } })),
  /** Revokes an MCP token by identifier. */
  revoke: (token_id: string) => mutate(client.DELETE("/mcp-tokens/{token_id}", { params: { path: { token_id } } })),
};

type AdminUserRole = paths["/admin/users/{principal_id}/role"]["patch"]["requestBody"]["content"]["application/json"]["role"];
export type CatalogCreate = paths["/admin/connectors"]["post"]["requestBody"]["content"]["application/json"];
export type CatalogUpdate = paths["/admin/connectors/{connector_id}"]["put"]["requestBody"]["content"]["application/json"];
type PrivateConnectorCreate = paths["/private-connectors"]["post"]["requestBody"]["content"]["application/json"];
type PrivateConnectorUpdate = paths["/private-connectors/{connector_id}"]["put"]["requestBody"]["content"]["application/json"];
type UsageQuery = NonNullable<paths["/usage"]["get"]["parameters"]["query"]>;
export type UsageScope = NonNullable<UsageQuery["scope"]>;
export type UsagePeriod = NonNullable<UsageQuery["days"]>;
export type UsageReport = components["schemas"]["UsageReport"];

export const privateConnectorsApi = {
  /** Fetches one private connector for editing or deletion. */
  get: (connectorId: string, signal?: AbortSignal) => read(client.GET(
    "/private-connectors/{connector_id}", { params: { path: connectionPath(connectorId) }, signal },
  )),
  /** Creates a private connector owned by the current user. */
  create: (body: PrivateConnectorCreate) => read(client.POST("/private-connectors", { body })),
  /** Updates a private connector using revision-aware input. */
  update: (connectorId: string, body: PrivateConnectorUpdate) => read(client.PUT(
    "/private-connectors/{connector_id}", { params: { path: connectionPath(connectorId) }, body },
  )),
  /** Deletes a private connector at the expected revision. */
  delete: (connectorId: string, expected_revision: number) => mutate(client.DELETE(
    "/private-connectors/{connector_id}",
    { params: { path: connectionPath(connectorId), query: { expected_revision } } },
  )),
  /** Probes a private connector endpoint for readiness. */
  test: (connectorId: string) => read(client.POST(
    "/private-connectors/{connector_id}/test", { params: { path: connectionPath(connectorId) } },
  )),
};

export const adminApi = {
  /** Lists portal users using a search query and page. */
  users: (q: string, page: number, signal?: AbortSignal) => read(client.GET(
    "/admin/users", { params: { query: { q, page } }, signal },
  )),
  /** Changes a portal user’s role. */
  setRole: (principal_id: string, role: AdminUserRole) => mutate(client.PATCH(
    "/admin/users/{principal_id}/role", { params: { path: { principal_id } }, body: { role } },
  )),
  /** Deletes a portal user and their associated access. */
  deleteUser: (principal_id: string) => mutate(client.DELETE(
    "/admin/users/{principal_id}", { params: { path: { principal_id } } },
  )),
  /** Fetches a user’s usage report for the requested period. */
  userUsage: (principal_id: string, days: UsagePeriod, signal?: AbortSignal) => read(client.GET(
    "/admin/users/{principal_id}/usage", { params: { path: { principal_id }, query: { days } }, signal },
  )),
  /** Fetches shared catalog drafts and deployment profiles. */
  catalog: (signal?: AbortSignal) => read(client.GET("/admin/connectors", { signal })),
  /** Fetches private connectors visible to an administrator. */
  userCatalog: (signal?: AbortSignal) => read(client.GET("/admin/user-connectors", { signal })),
  /** Fetches one user-owned connector for administrative editing. */
  userConnector: (connectorId: string, signal?: AbortSignal) => read(client.GET(
    "/admin/user-connectors/{connector_id}", { params: { path: connectionPath(connectorId) }, signal },
  )),
  /** Updates one user-owned connector as an administrator. */
  updateUserConnector: (connectorId: string, body: PrivateConnectorUpdate) => read(client.PUT(
    "/admin/user-connectors/{connector_id}", { params: { path: connectionPath(connectorId) }, body },
  )),
  /** Probes a shared catalog connector and returns approved tools. */
  probeConnector: (connector_id: string) => read(client.POST(
    "/admin/connectors/{connector_id}/test", { params: { path: { connector_id } } },
  )),
  /** Lists users and connection states for one shared connector. */
  connectorUsers: (connector_id: string, q: string, page: number, signal?: AbortSignal) => read(client.GET(
    "/admin/connectors/{connector_id}/users", { params: { path: { connector_id }, query: { q, page } }, signal },
  )),
  /** Creates a shared catalog draft. */
  createDraft: (body: CatalogCreate) => read(client.POST("/admin/connectors", { body })),
  /** Updates a shared catalog draft at its expected revision. */
  updateDraft: (connector_id: string, body: CatalogUpdate) => read(client.PUT(
    "/admin/connectors/{connector_id}", { params: { path: { connector_id } }, body },
  )),
  /** Deletes a shared catalog connector at its expected revision. */
  deleteConnector: (connector_id: string, expected_revision: number) => mutate(client.DELETE(
    "/admin/connectors/{connector_id}", { params: { path: { connector_id }, query: { expected_revision } } },
  )),
};

export const serviceAccountsApi = {
  /** Lists service accounts using a search query and page. */
  list: (q: string, page: number, signal?: AbortSignal) => read(client.GET(
    "/admin/service-accounts", { params: { query: { q, page } }, signal },
  )),
  /** Creates a service account and returns its initial password once. */
  create: (login: string, display_name: string) => read(client.POST(
    "/admin/service-accounts", { body: { login, display_name } },
  )),
  /** Updates a service account’s display name. */
  update: (principal_id: string, display_name: string) => read(client.PATCH(
    "/admin/service-accounts/{principal_id}", {
      params: { path: { principal_id } }, body: { display_name },
    },
  )),
  /** Deletes a service account and its associated access. */
  delete: (principal_id: string) => mutate(client.DELETE(
    "/admin/service-accounts/{principal_id}", { params: { path: { principal_id } } },
  )),
  /** Rotates a service-account password and returns the replacement once. */
  rotatePassword: (principal_id: string) => read(client.POST(
    "/admin/service-accounts/{principal_id}/password", { params: { path: { principal_id } } },
  )),
  /** Suspends or activates a service account. */
  setSuspended: (principal_id: string, suspended: boolean) => mutate(client.PUT(
    "/admin/service-accounts/{principal_id}/suspension", {
      params: { path: { principal_id } }, body: { suspended },
    },
  )),
  /** Fetches a service account’s usage report for the requested period. */
  usage: (principal_id: string, days: UsagePeriod, signal?: AbortSignal) => read(client.GET(
    "/admin/service-accounts/{principal_id}/usage", {
      params: { path: { principal_id }, query: { days } }, signal,
    },
  )),
};

export const usageApi = {
  /** Fetches self or global usage for the requested period. */
  get: (scope: UsageScope, days: UsagePeriod, signal?: AbortSignal) =>
    read(client.GET("/usage", { params: { query: { scope, days } }, signal })),
};

export type User = NonNullable<Awaited<ReturnType<typeof sessionApi.get>>["user"]>;
export type ConnectionList = Awaited<ReturnType<typeof connectionsApi.list>>;
export type Connector = ConnectionList["items"][number];
export type Tool = Awaited<ReturnType<typeof connectionsApi.tools>>["items"][number];
export type TokenList = Awaited<ReturnType<typeof tokensApi.list>>;
export type Token = TokenList["items"][number];
export type IssuedToken = Awaited<ReturnType<typeof tokensApi.create>>;
export type AdminUser = Awaited<ReturnType<typeof adminApi.users>>["items"][number];
export type ConnectorUser = Awaited<ReturnType<typeof adminApi.connectorUsers>>["items"][number];
export type AdminServiceAccount = Awaited<ReturnType<typeof serviceAccountsApi.list>>["items"][number];
export type IssuedServiceAccount = Awaited<ReturnType<typeof serviceAccountsApi.create>>;
export type CatalogDraft = Awaited<ReturnType<typeof adminApi.catalog>>["items"][number];
export type AdminUserConnector = Awaited<ReturnType<typeof adminApi.userCatalog>>["items"][number];
export type CatalogProfile = Awaited<ReturnType<typeof adminApi.catalog>>["profiles"][number];
