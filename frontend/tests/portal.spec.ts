import { expect, test } from "@playwright/test";
import type { Page, Route } from "@playwright/test";
import type { components } from "../src/api/schema";

type User = components["schemas"]["UserView"];
type Connector = components["schemas"]["ConnectorViewResponse"];
type Draft = components["schemas"]["CatalogDraft"];
type Profile = components["schemas"]["CatalogProfile"];
type MCPToken = components["schemas"]["TokenView"];

const created = "2026-01-01T12:00:00Z";
const csrf = "csrf-for-synthetic-test";
const connectorToken = "synthetic-connection-token";
const issued = "cmcp_synthetic-token-only-shown-once";
const portalEndpointError = "This is the Code Mode portal URL. Enter the URL of the MCP server to connect to.";
const owner: User = {
  id: "00000000-0000-4000-8000-000000000001", display_name: "Alice Example",
  email: "alice@example.test", role: "user", suspended: false, created_at: created,
};
const account: User = { ...owner, id: "00000000-0000-4000-8000-000000000002", display_name: "Bob Example" };

function assertWrite(route: Route) {
  expect(route.request().headers()["x-csrf-token"]).toBe(csrf);
  expect(route.request().headers().cookie).toBeUndefined();
}

async function seed(page: Page, role?: User["role"]) {
  await page.route("**/api/v1/session", async (route) => {
    if (route.request().method() === "DELETE") {
      assertWrite(route);
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fulfill({ json: {
      user: role ? { ...owner, role } : null,
      csrf_token: role ? csrf : null,
      login_url: "/auth/login",
    } });
  });
}

test("shows the identity-provider entry for a signed-out browser", async ({ page }) => {
  await seed(page);
  await page.goto("/connexions");
  const signIn = page.getByRole("region", { name: "Sign in to Code Mode" });
  const product = page.getByRole("complementary", { name: "Your tools, one place." });
  await expect(signIn).toBeVisible();
  await expect(product).toBeVisible();
  await expect(page.getByRole("link", { name: "Sign in with OIDC" })).toHaveAttribute("href", "/auth/login");
  await expect(page.locator(".portal-grid--sign-in")).toHaveCSS("background-size", "46px 46px");
  await expect(page.locator(".portal-grid--workspace")).toHaveCount(0);
  await expect(page.getByLabel("Login", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Administration" })).toHaveCount(0);
  const [formBounds, productBounds] = await Promise.all([signIn.boundingBox(), product.boundingBox()]);
  expect(productBounds!.x).toBeGreaterThan(formBounds!.x);
  expect(productBounds!.y).toBe(formBounds!.y);
});

test("shows a neutral sign-in form alongside OIDC on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await page.route("**/api/v1/session", (route) => {
    if (route.request().method() === "POST") {
      return route.fulfill({ status: 401, json: { detail: "Invalid login or password." } });
    }
    return route.fulfill({
      json: { user: null, csrf_token: null, login_url: "/auth/login", service_account_login_enabled: true },
    });
  });
  await page.goto("/");

  const card = page.getByRole("region", { name: "Sign in to Code Mode" });
  const login = card.getByLabel("Login", { exact: true });
  const password = card.getByLabel("Password", { exact: true });
  await expect(login).toHaveAttribute("autocomplete", "username");
  await expect(password).toHaveAttribute("autocomplete", "current-password");
  await expect(card.getByRole("link", { name: "Sign in with OIDC", exact: true })).toHaveAttribute("href", "/auth/login");
  await expect(card).not.toContainText(/service account/i);
  const product = page.getByRole("complementary", { name: "Your tools, one place." });
  await expect(product.getByText("Manage client access")).toBeVisible();
  const [formBounds, productBounds] = await Promise.all([card.boundingBox(), product.boundingBox()]);
  expect(productBounds!.y).toBeGreaterThan(formBounds!.y);
  expect(productBounds!.x).toBe(formBounds!.x);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await login.fill("example-login");
  await password.fill("fixture-password");
  await expect(password).toHaveAttribute("type", "password");
  await card.getByRole("button", { name: "Show password" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await card.getByRole("button", { name: "Hide password" }).click();
  await expect(password).toHaveAttribute("type", "password");
  await card.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(card.getByRole("alert")).toHaveText("The login or password is incorrect.");
  await expect(password).toBeFocused();
});

test("can pause the decorative background and respects reduced motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await seed(page);
  await page.goto("/");

  const aurora = page.locator(".aurora--mint");
  await expect(aurora).not.toHaveCSS("animation-name", "none");
  await page.getByRole("button", { name: "Pause animation" }).click();
  await expect(aurora).toHaveCSS("animation-play-state", "paused");
  await page.getByRole("button", { name: "Resume animation" }).click();
  await expect(aurora).toHaveCSS("animation-play-state", "running");

  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(aurora).toHaveCSS("animation-name", "none");
  await expect(page.getByRole("button", { name: "Pause animation" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Sign in with OIDC" })).toBeVisible();
});

test("filters and connects a personal service, then inspects available and excluded tools", async ({ page }) => {
  await seed(page, "user");
  const jira: Connector = {
    id: "jira", label: "Jira Cloud", description: "Track issues", tags: ["Development"], icon: "code",
    globally_enabled: true, enabled: false, status: "disconnected", credential_mode: "personal", active_count: 0, private_connector: false,
  };
  const inventory: Connector = {
    ...jira, id: "inventory", label: "Inventory", description: "Browse assets", tags: ["Internal"],
    globally_enabled: false, enabled: false, status: "connected", credential_mode: "anonymous", active_count: null, icon: null,
  };
  await page.route("**/api/v1/connections?*", async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const filters = {
      q: query.get("q") || "",
      tag: query.get("tag") || "",
      type: query.get("type") || "",
      status: query.get("status") || "",
    };
    const items = [jira, inventory].filter((item) =>
      (!filters.q || item.label.toLowerCase().includes(filters.q.toLowerCase()))
      && (!filters.tag || item.tags.includes(filters.tag))
      && (!filters.type || item.credential_mode === filters.type));
    await route.fulfill({ json: { items, total: 2, filters, options: {
      tags: [{ value: "Development", label: "Development" }, { value: "Internal", label: "Internal" }],
      types: [{ value: "personal", label: "Personal token" }], statuses: [],
    } } });
  });
  await page.route("**/api/v1/connections/jira/token", async (route) => {
    assertWrite(route);
    expect(route.request().postDataJSON()).toEqual({ token: connectorToken });
    jira.status = "connected";
    await route.fulfill({ status: 204 });
  });
  await page.route("**/api/v1/connections/jira/state", async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("PUT");
    const { enabled } = route.request().postDataJSON();
    jira.enabled = enabled;
    jira.active_count = enabled ? 1 : 0;
    await route.fulfill({ status: 204 });
  });
  await page.route("**/api/v1/connections/jira/tools?*", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const query = params.get("q") || "";
    const status = params.get("status") || "all";
    const tools = [{
      discovery_id: "jira-get-ticket",
      name: "jira___get_ticket",
      description: "Read a ticket.",
      status: "available",
      exclusion_reasons: [],
      redacted: false,
      input_schema: { text: '{"type":"object"}', truncated: false },
      output_schema: { text: '{"type":"object","properties":{"ticket_id":{"type":"string"}}}', truncated: false },
    }, {
      discovery_id: "jira-list-users",
      name: "jira___list_users",
      description: "List directory users.",
      status: "excluded",
      exclusion_reasons: ["not_allowlisted"],
      redacted: false,
      input_schema: { text: '{"type":"object","properties":{}}', truncated: false },
      output_schema: null,
    }];
    const needle = query.toLowerCase();
    const matching = tools.filter((tool) => !needle
      || tool.name.toLowerCase().includes(needle)
      || tool.description.toLowerCase().includes(needle));
    const items = matching.filter((tool) => status === "all" || tool.status === status);
    await route.fulfill({ json: {
      connector: jira,
      status: "ready",
      total: items.length,
      available_total: matching.filter((tool) => tool.status === "available").length,
      excluded_total: matching.filter((tool) => tool.status === "excluded").length,
      query,
      page: 1,
      page_count: 1,
      items,
    } });
  });

  await page.goto("/connexions");
  await expect(page.getByRole("heading", { name: "My connections" })).toBeVisible();
  const unavailable = page.getByRole("article", { name: "Inventory" });
  await expect(unavailable.getByText("Unavailable", { exact: true })).toBeVisible();
  await expect(unavailable.locator(".connection-icon")).toHaveAttribute("data-icon", "plug");
  await expect(unavailable.getByRole("button", { name: "Enable", exact: true })).toHaveCount(0);
  await expect(unavailable.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await page.getByLabel("Search MCPs").fill("jira");
  await expect(page).toHaveURL(/q=jira/);
  await expect(page.getByRole("heading", { name: "Inventory" })).toHaveCount(0);
  await page.getByRole("combobox", { name: "Tag", exact: true }).selectOption("Development");
  await expect(page.getByRole("button", { name: "Remove filter Development" })).toBeVisible();
  await page.getByRole("combobox", { name: "Authentication", exact: true }).selectOption("personal");
  await expect(page.getByRole("button", { name: "Remove filter Personal token" })).toBeVisible();
  expect(new URL(page.url()).searchParams.get("q")).toBe("jira");
  expect(new URL(page.url()).searchParams.get("tag")).toBe("Development");
  await page.getByRole("button", { name: "Remove filter Development" }).click();
  await expect(page.getByRole("button", { name: "Remove filter Development" })).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get("type")).toBe("personal");
  const jiraCard = page.getByRole("article", { name: "Jira Cloud" });
  await expect(jiraCard.locator(".connection-icon")).toHaveAttribute("data-icon", "code");
  await expect(jiraCard.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await jiraCard.getByRole("button", { name: "Add token" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Access token").fill(connectorToken);
  await dialog.getByRole("button", { name: "Save token" }).click();
  await expect(page.getByText("Connection token saved.")).toBeVisible();
  await expect(dialog).toHaveCount(0);
  await expect(jiraCard.getByText("Disabled", { exact: true })).toBeVisible();
  await expect(jiraCard.getByText("0 active users")).toBeVisible();
  await expect(jiraCard.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await jiraCard.getByRole("button", { name: "Enable", exact: true }).click();
  await expect(jiraCard.getByText("1 active user")).toBeVisible();
  const menu = jiraCard.getByLabel("More actions for Jira Cloud");
  await menu.click();
  await jiraCard.getByRole("button", { name: "Replace token" }).click();
  await expect(page.getByRole("dialog", { name: "Replace token for Jira Cloud" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toBeFocused();
  await jiraCard.getByRole("link", { name: "Explore tools" }).click();
  await expect(page.getByRole("heading", { name: "Tools for Jira Cloud" })).toBeVisible();
  const toolStatus = page.getByRole("combobox", { name: "Tool status" });
  await expect(toolStatus).toHaveValue("available");
  await expect(toolStatus.locator('option[value="available"]')).toHaveText("Available (1)");
  await expect(toolStatus.locator('option[value="excluded"]')).toHaveText("Excluded (1)");
  await expect(toolStatus.locator('option[value="all"]')).toHaveText("All tools (2)");
  await expect(page).not.toHaveURL(/[?&]status=/);
  const searchTools = page.getByRole("searchbox", { name: "Search tools" });
  await searchTools.fill("nonexistent");
  await expect(page.getByRole("heading", { name: "No tools match your search" })).toBeVisible();
  await expect(page).toHaveURL(/q=nonexistent/);
  await searchTools.clear();
  await expect(page.getByRole("heading", { name: "Available tools" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Excluded tools" })).toHaveCount(0);
  const availableTool = page.getByRole("article", { name: "jira___get_ticket" });
  await expect(availableTool.getByText("Available", { exact: true })).toBeVisible();
  const inputSummary = availableTool.locator("summary").filter({ hasText: "Input schema" });
  const outputSummary = availableTool.locator("summary").filter({ hasText: "Output schema" });
  const schemas = availableTool.locator("details");
  await expect(schemas).toHaveCount(2);
  await expect(schemas.nth(0)).not.toHaveAttribute("open", "");
  await expect(schemas.nth(1)).not.toHaveAttribute("open", "");
  await inputSummary.click();
  await expect(schemas.nth(0)).toHaveAttribute("open", "");
  await expect(schemas.nth(1)).toHaveAttribute("open", "");
  await expect(availableTool.getByText('{"type":"object"}', { exact: true })).toBeVisible();
  await outputSummary.click();
  await expect(schemas.nth(0)).not.toHaveAttribute("open", "");
  await expect(schemas.nth(1)).not.toHaveAttribute("open", "");
  await inputSummary.focus();
  await page.keyboard.press("Enter");
  await expect(schemas.nth(0)).toHaveAttribute("open", "");
  await expect(schemas.nth(1)).toHaveAttribute("open", "");
  await outputSummary.focus();
  await page.keyboard.press("Space");
  await expect(schemas.nth(0)).not.toHaveAttribute("open", "");
  await expect(schemas.nth(1)).not.toHaveAttribute("open", "");
  await expect(availableTool.getByRole("button")).toHaveCount(0);

  await toolStatus.selectOption("excluded");
  await expect(page).toHaveURL(/[?&]status=excluded/);
  await expect(page.getByRole("heading", { name: "Available tools" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Excluded tools" })).toBeVisible();
  const excludedTool = page.getByRole("article", { name: "jira___list_users" });
  await expect(excludedTool.getByText("Excluded", { exact: true })).toBeVisible();
  await expect(excludedTool.getByText("Not in the catalog allowlist", { exact: true })).toBeVisible();
  await expect(excludedTool.getByRole("button")).toHaveCount(0);

  await toolStatus.selectOption("all");
  await expect(page).toHaveURL(/[?&]status=all/);
  await expect(page.getByRole("heading", { name: "Available tools" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Excluded tools" })).toBeVisible();
  await page.goBack();
  await expect(toolStatus).toHaveValue("excluded");
  await expect(page).toHaveURL(/[?&]status=excluded/);

  await searchTools.fill("directory");
  await expect(page).toHaveURL(/q=directory/);
  await expect(page).toHaveURL(/[?&]status=excluded/);
  await expect(excludedTool).toBeVisible();
  await expect(toolStatus.locator('option[value="available"]')).toHaveText("Available (0)");
  await expect(toolStatus.locator('option[value="excluded"]')).toHaveText("Excluded (1)");
  await expect(toolStatus.locator('option[value="all"]')).toHaveText("All tools (1)");
  await toolStatus.selectOption("available");
  await expect(page).not.toHaveURL(/[?&]status=/);
  await expect(page.getByRole("heading", { name: "No tools match your search" })).toBeVisible();
  await searchTools.clear();
  await expect(availableTool).toBeVisible();
  await expect(excludedTool).toHaveCount(0);
});

test("keeps connection card footers aligned across connection states", async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
  await seed(page, "user");
  const ready: Connector = {
    id: "ready", label: "Ready MCP", description: "Browse approved workspace data.", tags: ["Development"], icon: "plug",
    globally_enabled: true, enabled: true, status: "connected", credential_mode: "anonymous", active_count: 1, private_connector: false,
  };
  const token: Connector = {
    ...ready, id: "token", label: "Token MCP", enabled: false, status: "disconnected",
    credential_mode: "personal", active_count: 2, icon: "key",
  };
  const privateConnector: Connector = {
    ...ready, id: "private", label: "Private MCP", active_count: null, private_connector: true,
  };
  const connectors = [ready, token, privateConnector];
  await page.route(/\/api\/v1\/connections(?:\?.*)?$/, (route) => route.fulfill({ json: {
    items: connectors,
    total: connectors.length,
    filters: { q: "", tag: "", type: "", status: "" },
    options: { tags: [], types: [], statuses: [] },
  } }));

  await page.goto("/connexions");
  const cards = connectors.map((connector) => page.getByRole("article", { name: connector.label, exact: true }));
  await Promise.all(cards.map((card) => expect(card).toBeVisible()));

  async function roundedBounds(selector: string, selectedCards = cards) {
    return Promise.all(selectedCards.map(async (card) => {
      const bounds = await card.locator(selector).boundingBox();
      expect(bounds).not.toBeNull();
      return { y: Math.round(bounds!.y), height: Math.round(bounds!.height) };
    }));
  }

  const cardBounds = await roundedBounds(":scope");
  const footerBounds = await roundedBounds(".connection-footer");
  const actionBounds = await roundedBounds(".connection-actions");
  const userBounds = await roundedBounds(".connection-users", cards.slice(0, 2));
  expect(new Set(cardBounds.map(({ height }) => height)).size).toBe(1);
  expect(new Set(footerBounds.map(({ y }) => y)).size).toBe(1);
  expect(new Set(actionBounds.map(({ y }) => y)).size).toBe(1);
  expect(new Set(userBounds.map(({ y }) => y)).size).toBe(1);
});

test("searches connections as the user types and shows loading while results refresh", async ({ page }) => {
  await seed(page, "user");
  const inventory: Connector = {
    id: "inventory", label: "Inventory", description: "Browse assets", tags: ["Internal"],
    globally_enabled: true, enabled: false, status: "connected", credential_mode: "anonymous", active_count: 0, icon: null, private_connector: false,
  };
  const directory: Connector = { ...inventory, id: "directory", label: "Directory" };
  const initialResponse = Promise.withResolvers<void>();
  const searchResponse = Promise.withResolvers<void>();
  const queries: string[] = [];
  await page.route("**/api/v1/connections?*", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const q = params.get("q") || "";
    const tag = params.get("tag") || "";
    queries.push(q);
    await (q ? searchResponse.promise : initialResponse.promise);
    const items = q ? [inventory] : [inventory, directory];
    await route.fulfill({ json: {
      items, total: 2, filters: { q, tag, type: "", status: "" },
      options: { tags: [{ value: "Internal", label: "Internal" }], types: [], statuses: [] },
    } });
  });

  try {
    await page.goto("/connexions?tag=Internal");
    const loading = page.getByRole("status").filter({ hasText: "Loading connections…" });
    await expect(loading).toBeVisible();
    initialResponse.resolve();
    await expect(loading).toHaveCount(0);
    const directoryCard = page.getByRole("article", { name: "Directory", exact: true });
    await expect(directoryCard).toBeVisible();
    const search = page.getByRole("searchbox", { name: "Search MCPs" });
    await search.pressSequentially("inventory");
    await expect(loading).toBeVisible();
    await expect(directoryCard).toBeVisible();
    await expect(page.locator('[aria-busy="true"]').filter({ has: directoryCard })).toBeVisible();
    searchResponse.resolve();
    await expect(loading).toHaveCount(0);
    await expect(directoryCard).toHaveCount(0);
    await expect(search).toBeFocused();
    await expect(page.getByRole("combobox", { name: "Tag", exact: true })).toHaveValue("Internal");
    expect(queries).toEqual(["", "inventory"]);
  } finally {
    initialResponse.resolve();
    searchResponse.resolve();
  }
});

test("requires explicit activation of published MCPs with shared access", async ({ page }) => {
  await seed(page, "user");
  const inventory: Connector = {
    id: "inventory", label: "Inventory", description: "Browse assets", tags: ["Internal"],
    globally_enabled: true, enabled: false, status: "connected", credential_mode: "anonymous", active_count: 0, icon: null, private_connector: false,
  };
  const directory: Connector = {
    ...inventory, id: "directory", label: "Directory", description: "Browse teams", credential_mode: "configured",
  };
  const connectors = [inventory, directory];
  await page.route("**/api/v1/connections?*", (route) => route.fulfill({ json: {
    items: connectors, total: connectors.length,
    filters: { q: "", tag: "", type: "", status: "" }, options: { tags: [], types: [], statuses: [] },
  } }));
  await page.route("**/api/v1/connections/*/state", async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("PUT");
    const id = new URL(route.request().url()).pathname.split("/").at(-2);
    const connector = connectors.find((item) => item.id === id);
    if (!connector) throw new Error(`Unexpected connector: ${id}`);
    const { enabled } = route.request().postDataJSON();
    connector.enabled = enabled;
    connector.active_count = enabled ? 1 : 0;
    await route.fulfill({ status: 204 });
  });

  await page.goto("/connexions");
  for (const connector of connectors) {
    const card = page.getByRole("article", { name: connector.label, exact: true });
    const enable = card.getByRole("button", { name: "Enable", exact: true });
    const explore = card.getByRole("link", { name: "Explore tools" });
    await expect(card.getByText("Disabled", { exact: true })).toBeVisible();
    await expect(card.getByText("0 active users")).toBeVisible();
    await expect(explore).toHaveCount(0);
    await enable.click();
    await expect(card.getByText("Enabled", { exact: true })).toBeVisible();
    await expect(card.getByText("1 active user")).toBeVisible();
    await expect(explore).toBeVisible();
    await card.getByLabel(`More actions for ${connector.label}`).click();
    await card.getByRole("button", { name: "Disable connection" }).click();
    await expect(enable).toBeVisible();
    await expect(explore).toHaveCount(0);
    await expect(card.getByText("0 active users")).toBeVisible();
    await expect(card.getByRole("heading", { name: connector.label })).toBeFocused();
  }
});

test("reveals a newly issued MCP token once and then revokes it", async ({ page }) => {
  await seed(page, "user");
  const tokens: MCPToken[] = [];
  await page.route("**/api/v1/mcp-tokens", async (route) => {
    if (route.request().method() === "POST") {
      assertWrite(route);
      const { label } = route.request().postDataJSON();
      const record = {
        id: "00000000-0000-4000-8000-000000000003", label, created_at: created,
        expires_at: "2099-01-01T00:00:00Z", revoked_at: null,
      };
      tokens.push(record);
      await route.fulfill({ status: 201, json: { record, token: issued } });
      return;
    }
    await route.fulfill({ json: {
      items: tokens, mcp_url: "http://localhost:8080/mcp", opencode_v1: '{"mcp":{}}', opencode_v2: '{"mcp":{"servers":{}}}',
    } });
  });
  await page.route("**/api/v1/mcp-tokens/*", async (route) => {
    assertWrite(route);
    if (tokens[0]) tokens[0].revoked_at = created;
    await route.fulfill({ status: 204 });
  });
  await page.goto("/acces-mcp");
  await page.getByLabel("Token label").fill("IDE");
  await page.getByRole("button", { name: "Generate token" }).click();
  const dialog = page.getByRole("dialog", { name: "Your token is ready" });
  await expect(dialog.getByText(issued)).toBeVisible();
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText(issued)).toHaveCount(0);
  const revoke = page.getByRole("button", { name: "Revoke IDE" });
  await revoke.click();
  const revokeDialog = page.getByRole("dialog", { name: "Revoke IDE?" });
  await revokeDialog.getByRole("button", { name: "Cancel" }).click();
  await expect(revoke).toBeFocused();
  expect(tokens[0]?.revoked_at).toBeNull();
  await revoke.click();
  await revokeDialog.getByRole("button", { name: "Revoke token", exact: true }).click();
  await expect(page.getByText("Revoked", { exact: true })).toBeVisible();
});

test("creates a service account in a dialog and shows its password once", async ({ page }) => {
  await seed(page, "admin");
  const serviceAccount: components["schemas"]["ServiceAccountView"] = {
    id: "00000000-0000-4000-8000-000000000003",
    login: "inventory-service",
    display_name: "Inventory service",
    suspended: false,
    created_at: created,
    password_changed_at: created,
  };
  const password = "synthetic-service-password-only-shown-once";
  let accountCreated = false;
  await page.route(/\/api\/v1\/admin\/service-accounts(?:\?.*)?$/, async (route) => {
    if (route.request().method() === "POST") {
      assertWrite(route);
      expect(route.request().postDataJSON()).toEqual({
        login: serviceAccount.login, display_name: serviceAccount.display_name,
      });
      accountCreated = true;
      await route.fulfill({ status: 201, json: { account: serviceAccount, password } });
      return;
    }
    const items = accountCreated ? [serviceAccount] : [];
    await route.fulfill({ json: { items, total: items.length, page: 1, page_count: 1 } });
  });

  await page.goto("/administration/service-accounts");
  const open = page.getByRole("button", { name: "Create service account", exact: true });
  const dialog = page.getByRole("dialog", { name: "Create service account" });
  const login = dialog.getByLabel("Login", { exact: true });
  const displayName = dialog.getByLabel("Display name", { exact: true });
  await expect(open).toHaveAttribute("aria-haspopup", "dialog");
  await expect(page.getByLabel("Login", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Display name", { exact: true })).toHaveCount(0);

  await open.click();
  await expect(login).toBeFocused();
  await login.fill("abandoned-login");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(open).toBeFocused();

  await open.click();
  await expect(login).toHaveValue("");
  await login.fill(serviceAccount.login);
  await displayName.fill(serviceAccount.display_name);
  await dialog.getByRole("button", { name: "Create service account", exact: true }).click();
  await expect(dialog).toHaveCount(0);

  const issuedAccount = page.getByRole("dialog", { name: "Service account created" });
  const secret = issuedAccount.getByLabel(`Password for ${serviceAccount.login}`);
  await expect(secret).toHaveText(password);
  await issuedAccount.getByRole("button", { name: "Done" }).click();
  await expect(secret).toHaveCount(0);
  await expect(page.getByRole("rowheader", { name: serviceAccount.display_name })).toBeVisible();
});

test("admin opens MCP users and confirms deletion of a disposable MCP and user", async ({ page }) => {
  await seed(page, "admin");
  const profile: Profile = {
    id: "jira", label: "Jira profile", namespace: "jira", description: "", tags: [],
    allowed_tools: [{ name: "get_issue" }], credential_mode: "personal", endpoint: "http://jira.example.test/mcp",
    outbound_header: "Authorization", tls_material_available: null,
  };
  const archived: Draft = {
    id: "archived-jira", label: "Archived Jira", namespace: "archived-jira", profile_id: "jira",
    description: "", tags: [], allowed_tools: [{ name: "get_issue" }], revision: 3, enabled: false, archived: true,
    endpoint: profile.endpoint, icon: null,
  };
  const drafts: Draft[] = [];
  const accounts = [{ ...owner, role: "admin" }, account];
  let connectorDeleteCount = 0;
  let userDeleteCount = 0;
  const userUsagePeriods: number[] = [];
  await page.route("**/api/v1/admin/connectors", async (route) => {
    if (route.request().method() === "POST") {
      assertWrite(route);
      const body = route.request().postDataJSON();
      expect(body.endpoint).toBe(profile.endpoint);
      expect(body.connector_id).toBe("team-jira");
      expect(body.namespace).toBe("team-jira");
      expect(body.icon).toBe("terminal");
      expect(body.allowed_tools).toEqual([{ name: "get_issue" }]);
      expect(body.enabled).toBe(false);
      const draft = { ...body, id: body.connector_id, profile_id: profile.id, revision: 1, archived: false };
      drafts.push(draft);
      await route.fulfill({ status: 201, json: draft });
      return;
    }
    await route.fulfill({ json: { profiles: [profile], items: [...drafts, archived] } });
  });
  await page.route(/\/api\/v1\/admin\/connectors\/team-jira(?:\?.*)?$/, async (route) => {
    assertWrite(route);
    if (route.request().method() === "DELETE") {
      expect(new URL(route.request().url()).searchParams.get("expected_revision")).toBe("2");
      connectorDeleteCount++;
      drafts.length = 0;
      await route.fulfill({ status: 204 });
      return;
    }
    const body = route.request().postDataJSON();
    expect(body.expected_revision).toBe(1);
    expect(body.connection).toBeUndefined();
    expect(body.reset_access).toBeFalsy();
    expect(body.icon).toBe("code");
    Object.assign(drafts[0]!, body, { revision: 2 });
    await route.fulfill({ json: drafts[0] });
  });
  await page.route("**/api/v1/admin/connectors/team-jira/test", async (route) => {
    assertWrite(route);
    await route.fulfill({ json: { status: "personal", tools: [] } });
  });
  await page.route("**/api/v1/admin/connectors/team-jira/users?*", async (route) => {
    const q = new URL(route.request().url()).searchParams.get("q") || "";
    const items = q === "Bob" ? [{
      principal_id: account.id, display_name: account.display_name, configured: true, enabled: true, status: "connected",
    }] : [];
    await route.fulfill({ json: { items, total: items.length, page: 1, page_count: 1 } });
  });
  await page.route("**/api/v1/admin/users?*", async (route) => {
    await route.fulfill({ json: { total: accounts.length, items: accounts, page: 1, page_count: 1 } });
  });
  await page.route(`**/api/v1/admin/users/${account.id}/usage?*`, async (route) => {
    expect(route.request().method()).toBe("GET");
    const request = new URL(route.request().url());
    expect(request.pathname).toBe(`/api/v1/admin/users/${account.id}/usage`);
    const days = Number(request.searchParams.get("days"));
    expect([7, 30, 90]).toContain(days);
    userUsagePeriods.push(days);
    const calls = days === 7 ? 3 : 12;
    const totals = {
      calls, successes: calls - 1, errors: 1, timeouts: 0, cancellations: 0,
      pending_admissions: 0, duration_sum_ms: 20 * calls, duration_count: calls,
      average_duration_ms: 20, success_rate: (calls - 1) / calls,
    };
    await route.fulfill({ json: {
      scope: "self", days, through_day: "2026-12-05", updated_at: "2026-12-05T12:00:00Z",
      totals, series: [{ day: "2026-12-05", ...totals }],
    } });
  });
  await page.route(`**/api/v1/admin/users/${account.id}/role`, async (route) => {
    assertWrite(route);
    account.role = route.request().postDataJSON().role;
    await route.fulfill({ status: 204 });
  });
  await page.route(`**/api/v1/admin/users/${account.id}`, async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("DELETE");
    accounts.pop();
    userDeleteCount++;
    await route.fulfill({ status: 204 });
  });

  await page.goto("/administration");
  await expect(page.getByRole("link", { name: "Audit log" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Trusted identities" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Deployment profiles" })).toHaveCount(0);
  const archivedActions = page.getByLabel("More actions for Archived Jira");
  await archivedActions.click();
  await expect(page.getByRole("button", { name: "Delete Archived Jira" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Edit Archived Jira" })).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(archivedActions).toBeFocused();
  await page.getByRole("button", { name: "Add MCP" }).click();
  const dialog = page.getByRole("dialog");
  const endpoint = dialog.getByLabel("MCP endpoint", { exact: true });
  await expect(endpoint).toHaveAttribute("type", "url");
  await endpoint.fill(profile.endpoint);
  const identifier = dialog.getByLabel("Portal identifier", { exact: true });
  const toolPrefix = dialog.getByLabel("Tool name prefix", { exact: true });
  await expect(identifier).toHaveAccessibleDescription(/unique/i);
  await identifier.fill("team-jira");
  await toolPrefix.fill("finance-tools");
  await expect(toolPrefix).toHaveAccessibleDescription(/finance-tools___get_ticket/);
  await toolPrefix.fill("team-jira");
  await expect(toolPrefix).toHaveAccessibleDescription(/team-jira___get_ticket/);
  const toolExample = dialog.getByText("team-jira___get_ticket", { exact: true }).filter({ visible: true });
  await expect(toolExample).toBeVisible();
  await dialog.getByLabel("Display name").fill("Team Jira");
  const iconPicker = dialog.getByRole("button", { name: /^MCP icon\b/ });
  const iconSearch = dialog.getByRole("searchbox", { name: "Search icons" });
  const terminalIcon = dialog.getByRole("button", { name: "Terminal", exact: true });
  const shieldIcon = dialog.getByRole("button", { name: "Shield", exact: true });
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Automatic/);
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await expect(iconSearch).toBeHidden();
  await expect(terminalIcon).toBeHidden();
  await iconPicker.press("Enter");
  await expect(iconPicker).toHaveAttribute("aria-expanded", "true");
  await expect(iconSearch).toBeFocused();
  await expect(dialog.getByRole("button", { name: "Automatic", exact: true })).toHaveAttribute("aria-pressed", "true");
  await iconSearch.fill("CoMmAnD");
  await iconSearch.press("Enter");
  await expect(dialog.getByRole("heading", { name: "Identify the server" })).toBeVisible();
  await expect(terminalIcon).toBeVisible();
  await expect(shieldIcon).toBeHidden();
  await iconSearch.press("ArrowDown");
  await expect(terminalIcon).toBeFocused();
  await terminalIcon.press("Enter");
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Terminal/);
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await expect(iconPicker).toBeFocused();
  await expect(iconSearch).toBeHidden();
  await iconPicker.click();
  await iconSearch.fill("non-matching-icon-xyz");
  await expect(dialog.getByText("No icons match your search.")).toBeVisible();
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Terminal/);
  await iconSearch.fill("");
  await expect(shieldIcon).toBeVisible();
  await expect(terminalIcon).toHaveAttribute("aria-pressed", "true");
  await iconSearch.press("Escape");
  await expect(dialog).toBeVisible();
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await expect(iconPicker).toBeFocused();
  await expect(iconSearch).toBeHidden();
  const next = dialog.getByRole("button", { name: "Continue" });
  await next.click();
  await expect(dialog.getByRole("heading", { name: "Configure authentication" })).toBeFocused();
  await next.click();
  await expect(dialog.getByLabel("Tool name or names")).toHaveValue("get_issue");
  await next.click();
  await expect(toolExample).toBeVisible();
  await dialog.getByRole("button", { name: "Save MCP" }).click();
  const teamJira = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: "Team Jira" }) });
  await expect(teamJira).toBeVisible();
  await expect(teamJira.locator(".catalog-mark")).toHaveAttribute("data-icon", "terminal");
  await expect(page.getByText("Revision 1")).toHaveCount(0);
  const catalogSearch = page.getByLabel("Search MCPs");
  await catalogSearch.fill("not in the catalog");
  await expect(page.getByText("No MCPs match your filters.")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  const usersButton = page.getByRole("button", { name: "User connections for Team Jira" });
  await usersButton.click();
  const connectedUsers = page.getByRole("dialog", { name: "User connections for Team Jira" });
  await connectedUsers.getByLabel("Search users").fill("Bob");
  await expect(connectedUsers.getByRole("rowheader", { name: account.display_name })).toBeVisible();
  await connectedUsers.getByRole("button", { name: "Close", exact: true }).click();
  await expect(usersButton).toBeFocused();
  const catalogActions = page.getByLabel("More actions for Team Jira");
  await catalogActions.click();
  await page.getByRole("button", { name: "Test Team Jira" }).click();
  await expect(page.getByText("Users can test this connector with their own credentials.")).toBeVisible();
  await catalogActions.click();
  await page.getByRole("button", { name: "Edit Team Jira" }).click();
  await expect(endpoint).toHaveValue(profile.endpoint);
  await expect(endpoint).toBeEditable();
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Terminal/);
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await iconPicker.click();
  await expect(terminalIcon).toHaveAttribute("aria-pressed", "true");
  const codeIcon = dialog.getByRole("button", { name: "Code", exact: true });
  await codeIcon.press("Space");
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Code/);
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await dialog.getByLabel("Enabled in the catalog").check();
  await dialog.getByRole("button", { name: "Save MCP" }).click();
  await expect(page.getByText("MCP updated.")).toBeVisible();
  await expect(teamJira.locator(".catalog-mark")).toHaveAttribute("data-icon", "code");
  const deleteMcp = page.getByRole("button", { name: "Delete Team Jira" });
  await catalogActions.click();
  await deleteMcp.click();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(catalogActions).toBeFocused();
  expect(connectorDeleteCount).toBe(0);
  await catalogActions.click();
  await deleteMcp.click();
  await dialog.getByRole("button", { name: "Delete MCP", exact: true }).click();
  await expect(page.getByText("MCP deleted.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Team Jira" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "MCP catalog", exact: true })).toBeFocused();
  expect(connectorDeleteCount).toBe(1);
  await page.getByRole("link", { name: "Users", exact: true }).click();
  await expect(page.getByRole("button", { name: `Delete ${owner.display_name}` })).toHaveCount(0);
  const row = page.getByRole("row").filter({ has: page.getByRole("rowheader", { name: account.display_name }) });
  const userActions = row.getByLabel(`More actions for ${account.display_name}`);
  await userActions.click();
  await row.getByRole("button", { name: "View statistics", exact: true }).click();
  const usageDialog = page.getByRole("dialog", { name: `Usage for ${account.display_name}`, exact: true });
  await expect(usageDialog).toBeVisible();
  await expect.poll(() => userUsagePeriods.at(-1)).toBe(30);
  const usageCalls = usageDialog.locator(".usage-card").filter({ hasText: "Upstream calls" });
  await expect(usageCalls.getByText("12", { exact: true })).toBeVisible();
  await expect(usageDialog.getByText("91.7%", { exact: true })).toBeVisible();
  await expect(usageDialog.getByRole("img", { name: /daily calls/i })).toBeVisible();
  await usageDialog.getByRole("combobox", { name: "Period", exact: true }).selectOption("7");
  await expect.poll(() => userUsagePeriods.at(-1)).toBe(7);
  await expect(usageCalls.getByText("3", { exact: true })).toBeVisible();
  await expect(usageDialog.getByText("66.7%", { exact: true })).toBeVisible();
  await usageDialog.getByRole("button", { name: "Dismiss dialog" }).click();
  await expect(usageDialog).toHaveCount(0);
  await expect(userActions).toBeFocused();
  await userActions.click();
  await row.getByRole("button", { name: "Make administrator" }).click();
  await expect(row.getByRole("cell", { name: "Administrator" })).toBeVisible();
  const deleteUser = row.getByRole("button", { name: `Delete ${account.display_name}` });
  await userActions.click();
  await deleteUser.click();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(userActions).toBeFocused();
  expect(userDeleteCount).toBe(0);
  await userActions.click();
  await deleteUser.click();
  await dialog.getByRole("button", { name: "Delete user", exact: true }).click();
  await expect(page.getByText("User deleted.")).toBeVisible();
  await expect(row).toHaveCount(0);
  await expect(page.getByLabel("Search accounts")).toBeFocused();
  expect(userDeleteCount).toBe(1);
});

test("usage reports change period and request only the selected account scope", async ({ page }) => {
  await seed(page, "admin");
  const queries: string[] = [];
  await page.route("**/api/v1/usage?*", async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const scope = query.get("scope");
    const days = Number(query.get("days"));
    queries.push(`${scope}:${days}`);
    const calls = scope === "self" ? 4 : 20;
    const totals = {
      calls, successes: calls - 1, errors: 1, timeouts: 0, cancellations: 0,
      pending_admissions: 1, duration_sum_ms: 20 * calls, duration_count: calls,
      average_duration_ms: 20, success_rate: (calls - 1) / calls,
    };
    await route.fulfill({ json: {
      scope, days, through_day: "2026-12-05", updated_at: new Date().toISOString(),
      totals, series: [{ day: "2026-12-05", ...totals }],
    } });
  });
  await page.goto("/usage");
  await expect(page.getByRole("heading", { name: "My usage" })).toBeVisible();
  await expect(page.getByText("75%", { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: /daily calls/i })).toBeVisible();
  await expect(page.getByRole("slider")).toHaveCount(0);
  await expect(page.getByText("Admissions awaiting an outcome · 1")).toBeVisible();
  await page.getByRole("combobox", { name: "Period", exact: true }).selectOption("7");
  await expect.poll(() => queries.at(-1)).toBe("self:7");
  await page.goto("/administration/usage");
  await expect(page.getByRole("heading", { name: "Global usage" })).toBeVisible();
  await expect(page.getByText("95%", { exact: true })).toBeVisible();
  expect(queries).toEqual(["self:30", "self:7", "global:30"]);
});

test("administrators can filter and edit user MCPs", async ({ page }) => {
  await seed(page, "admin");
  const memberConnector: Draft = {
    id: "p-alice-inventory", label: "Private inventory", description: "Asset lookup",
    tags: ["Inventory"], icon: "database", archived: false, enabled: true,
    profile_id: "", revision: 1, namespace: "p-alice-inventory",
    endpoint: "https://inventory.example.test/mcp", allowed_tools: [{ name: "get_asset" }],
    authentication: { method: "mtls", scope: "personal" },
  };
  let edited = false;
  let userCatalogRequests = 0;
  await page.route("**/api/v1/admin/connectors", (route) =>
    route.fulfill({ json: { items: [], profiles: [] } }));
  await page.route("**/api/v1/admin/user-connectors", (route) => {
    userCatalogRequests++;
    return route.fulfill({ json: { items: [
      {
        id: memberConnector.id, label: memberConnector.label, description: memberConnector.description,
        tags: memberConnector.tags, icon: memberConnector.icon, archived: false, enabled: true,
        owner_id: owner.id, owner_name: owner.display_name, owner_email: owner.email,
      },
      {
        id: "p-bob-notes", label: "Personal notes", description: "", tags: [], icon: null,
        archived: false, enabled: false,
        owner_id: account.id, owner_name: account.display_name, owner_email: "bob@example.test",
      },
    ] } });
  });
  await page.route("**/api/v1/admin/user-connectors/p-alice-inventory", async (route) => {
    if (route.request().method() === "PUT") {
      assertWrite(route);
      const body = route.request().postDataJSON();
      expect(body.expected_revision).toBe(1);
      expect(body.description).toBe("Internal assets");
      expect(body.connection).toBeUndefined();
      expect(body.credentials).toBeUndefined();
      if (!body.reset_access) {
        await route.fulfill({ status: 409, json: {
          code: "catalog_access_reset_required",
          detail: "Confirm that existing access and connections will be reset.",
        } });
        return;
      }
      memberConnector.description = body.description;
      memberConnector.revision++;
      edited = true;
    }
    await route.fulfill({ json: memberConnector });
  });

  await page.goto("/administration");
  const ownership = page.getByRole("combobox", { name: "MCP ownership" });
  await expect(page.getByText("The MCP catalog is empty.")).toBeVisible();
  await expect(ownership).toHaveValue("shared");
  expect(userCatalogRequests).toBe(0);
  await ownership.selectOption({ label: "User MCPs" });
  const inventory = page.getByRole("listitem").filter({
    has: page.getByRole("heading", { name: "Private inventory", exact: true }),
  });
  const notes = page.getByRole("listitem").filter({
    has: page.getByRole("heading", { name: "Personal notes", exact: true }),
  });
  await expect(inventory.getByText("Enabled", { exact: true })).toBeVisible();
  await expect(inventory.getByText("alice@example.test", { exact: false })).toBeVisible();
  await expect(notes.getByText("Disabled", { exact: true })).toBeVisible();
  const search = page.getByRole("searchbox", { name: "Search MCPs" });
  const status = page.getByRole("combobox", { name: "MCP status" });
  await search.fill("bob@example.test");
  await expect(notes).toBeVisible();
  await expect(inventory).toHaveCount(0);
  await status.selectOption("enabled");
  await expect(page.getByText("No MCPs match your filters.")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(ownership).toHaveValue("user");
  await expect(inventory).toBeVisible();
  await inventory.getByRole("button", { name: "Edit Private inventory" }).click();
  const editor = page.getByRole("dialog", { name: "Edit Private inventory" });
  await expect(editor.getByLabel("MCP endpoint")).toHaveValue(memberConnector.endpoint!);
  await editor.getByLabel("Description").fill("Internal assets");
  await editor.getByRole("button", { name: "Save MCP" }).click();
  const reset = editor.getByRole("checkbox", { name: "Reset existing access" });
  await expect(reset).toHaveAccessibleDescription(/removes saved TLS certificates and private keys/);
  expect(edited).toBe(false);
  await reset.check();
  await editor.getByRole("button", { name: "Save MCP" }).click();
  await expect(editor).toHaveCount(0);
  await expect(inventory.getByText("Internal assets")).toBeVisible();
  expect(edited).toBe(true);
  await ownership.selectOption({ label: "Shared MCPs" });
  await expect(page.getByText("The MCP catalog is empty.")).toBeVisible();
  await expect(inventory).toHaveCount(0);
  expect(userCatalogRequests).toBe(2);
});

test("the Add MCP wizard saves shared OAuth credentials with a discovery endpoint", async ({ page }) => {
  await seed(page, "admin");
  const endpointUrl = "https://shared.example.test/mcp";
  const discoveryUrl = "https://identity.example.test/.well-known/openid-configuration";
  const clientSecret = "fixture-shared-client-secret";
  const drafts: Draft[] = [];
  await page.route("**/api/v1/admin/connectors", async (route) => {
    if (route.request().method() === "POST") {
      assertWrite(route);
      const body = route.request().postDataJSON();
      expect(body.authentication).toEqual({ method: "oauth", scope: "shared", discovery_url: discoveryUrl, oauth_scope: "mcp:read" });
      expect(body.credentials).toEqual({ client_id: "fixture-client", client_secret: clientSecret });
      expect(body.allowed_tools).toEqual([{ name: "list_items" }]);
      expect(body.endpoint).toBe(endpointUrl);
      expect(body.enabled).toBe(false);
      drafts.push({
        id: body.connector_id, label: body.label, namespace: body.namespace, description: "", tags: [],
        profile_id: "", archived: false, allowed_tools: body.allowed_tools, revision: 1,
        enabled: false, endpoint: endpointUrl, authentication: body.authentication,
      });
      await route.fulfill({ status: 201, json: drafts[0] });
      return;
    }
    await route.fulfill({ json: { profiles: [], items: drafts } });
  });

  await page.goto("/administration");
  await page.getByRole("button", { name: "Add MCP" }).click();
  const dialog = page.getByRole("dialog", { name: "Add MCP" });
  const next = dialog.getByRole("button", { name: "Continue" });
  const progress = dialog.getByRole("list", { name: "Setup progress" });
  await expect(progress.locator('[aria-current="step"]')).toContainText("Server");
  await next.click();
  await expect(dialog.getByRole("heading", { name: "Identify the server" })).toBeVisible();
  const endpoint = dialog.getByLabel("MCP endpoint");
  const portal = new URL(page.url()).origin;
  await endpoint.fill(portal.replace(/^http:/, "https:"));
  await expect(endpoint).toHaveAttribute("aria-invalid", "true");
  await expect(endpoint).toHaveAccessibleDescription(new RegExp(portalEndpointError));
  await expect(dialog.getByRole("alert")).toHaveText(portalEndpointError);
  await dialog.getByLabel("Display name").fill("Shared search");
  await dialog.getByLabel("Portal identifier").fill("shared-search");
  await dialog.getByLabel("Tool name prefix").fill("shared-search");
  await next.click();
  await expect(progress.locator('[aria-current="step"]')).toContainText("Server");
  await endpoint.fill(endpointUrl);
  await expect(dialog.getByRole("alert")).toHaveCount(0);
  await next.click();
  await dialog.getByLabel("Authentication method").selectOption("oauth");
  await dialog.getByRole("radio", { name: /Configured by each user/ }).check();
  await expect(dialog.getByLabel("Client secret")).toHaveCount(0);
  await dialog.getByRole("radio", { name: /Shared by the organization/ }).check();
  await dialog.getByLabel("OAuth endpoint source").selectOption("discovery");
  await dialog.getByLabel("Well-known configuration URL").fill(discoveryUrl);
  await dialog.getByLabel("OAuth scope (optional)").fill("mcp:read");
  await dialog.getByLabel("Client ID", { exact: true }).fill("fixture-client");
  await dialog.getByLabel("Client secret", { exact: true }).fill(clientSecret);
  await next.click();
  await dialog.getByRole("button", { name: "Add selector" }).click();
  await dialog.getByLabel("Tool name or names").fill("list_items");
  await next.click();
  await expect(dialog.getByRole("heading", { name: "Review this MCP" })).toBeFocused();
  await expect(dialog.getByLabel("Client secret")).not.toBeVisible();
  await expect(dialog.getByText(clientSecret)).toHaveCount(0);
  await dialog.getByRole("button", { name: "Save MCP" }).click();
  await expect(page.getByRole("heading", { name: "Shared search" })).toBeVisible();
});

test("an administrator can rename the tool prefix and replace a connector's access", async ({ page }) => {
  await seed(page, "admin");
  const endpoint = "https://shared.example.test/mcp";
  const replacementEndpoint = "https://replacement.example.test/mcp";
  const discoveryUrl = "https://identity.example.test/.well-known/openid-configuration";
  const label = "Shared reconfiguration";
  let draft: Draft = {
    id: "shared-reconfigure", label, namespace: "shared-tools", profile_id: "", archived: false,
    description: "", tags: [], allowed_tools: [{ name: "list_items" }], enabled: true, revision: 1, endpoint,
    authentication: { method: "oauth", scope: "shared", discovery_url: discoveryUrl },
  };
  let writes = 0;
  await page.route("**/api/v1/admin/connectors", (route) => route.fulfill({ json: { profiles: [], items: [draft] } }));
  await page.route("**/api/v1/admin/connectors/shared-reconfigure", async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("PUT");
    const body = route.request().postDataJSON();
    writes += 1;
    if (writes === 1) {
      expect(body.expected_revision).toBe(1);
      expect(body.namespace).toBe("finance-tools");
      expect(body.connection).toBeUndefined();
      expect(body.reset_access).toBeFalsy();
      draft = { ...draft, namespace: body.namespace, revision: 2 };
    } else {
      expect(writes).toBe(2);
      expect(body.expected_revision).toBe(2);
      expect(body.new_connector_id).toBe("replacement-shared");
      expect(body.reset_access).toBe(true);
      expect(body.connection).toMatchObject({
        endpoint: replacementEndpoint, use_deployment_profile: false,
        authentication: { method: "bearer", scope: "shared" },
      });
      expect(body.connection.profile_id ?? null).toBeNull();
      expect(body.credentials).toEqual({ token: connectorToken });
      draft = {
        ...draft, id: body.new_connector_id, endpoint: body.connection.endpoint,
        authentication: body.connection.authentication, revision: 3,
      };
    }
    await route.fulfill({ json: draft });
  });

  await page.goto("/administration");
  const openEdit = async () => {
    await page.getByLabel(`More actions for ${label}`).click();
    await page.getByRole("button", { name: `Edit ${label}` }).click();
  };
  await openEdit();
  const dialog = page.getByRole("dialog", { name: `Edit ${label}` });
  const save = dialog.getByRole("button", { name: "Save MCP" });
  const reset = dialog.getByRole("checkbox", { name: "Reset existing access" });
  const saveAndRefresh = async () => {
    const refreshed = page.waitForResponse((response) =>
      new URL(response.url()).pathname === "/api/v1/admin/connectors" && response.request().method() === "GET",
    );
    await save.click();
    await refreshed;
    await expect(dialog).toHaveCount(0);
    await expect(page.getByText("Loading the catalog…")).toHaveCount(0);
  };
  await expect(dialog.getByLabel("MCP endpoint")).toHaveValue(endpoint);
  await expect(dialog.getByLabel("Authentication method")).toHaveValue("oauth");
  await expect(dialog.getByLabel("Well-known configuration URL")).toHaveValue(discoveryUrl);
  await expect(dialog.getByRole("radio", { name: /Shared by the organization/ })).toBeChecked();
  await dialog.getByLabel("Tool name prefix").fill("finance-tools");
  await expect(reset).toHaveCount(0);
  await saveAndRefresh();
  expect(writes).toBe(1);

  await openEdit();
  await expect(dialog.getByLabel("Tool name prefix")).toHaveValue("finance-tools");
  await dialog.getByLabel("Portal identifier").fill("replacement-shared");
  await dialog.getByLabel("MCP endpoint").fill(replacementEndpoint);
  await dialog.getByLabel("Authentication method").selectOption("bearer");
  await dialog.getByRole("radio", { name: /Shared by the organization/ }).check();
  await dialog.getByLabel("Access token", { exact: true }).fill(connectorToken);
  await expect(reset).not.toBeChecked();
  await save.click();
  await expect(reset).toBeFocused();
  expect(writes).toBe(1);
  await reset.check();
  await saveAndRefresh();
  expect(writes).toBe(2);
  await openEdit();
  await expect(dialog.getByLabel("Portal identifier")).toHaveValue("replacement-shared");
  await expect(dialog.getByLabel("MCP endpoint")).toHaveValue(replacementEndpoint);
  await expect(dialog.getByLabel("Authentication method")).toHaveValue("bearer");
  await expect(dialog.getByLabel("Access token", { exact: true })).toHaveCount(0);
});

test("personal mTLS setup uploads PEM files and keeps activation separate", async ({ page }) => {
  await seed(page, "user");
  const connector: Connector = {
    id: "secure", label: "Secure inventory", description: "", tags: [], active_count: 0,
    globally_enabled: true, enabled: false, status: "disconnected", credential_mode: "personal",
    authentication_method: "mtls", private_connector: false,
  };
  const certificate = "-----BEGIN CERTIFICATE-----\nfixture-certificate\n-----END CERTIFICATE-----\n";
  const privateKey = "-----BEGIN PRIVATE KEY-----\nfixture-private-key\n-----END PRIVATE KEY-----\n";
  const file = (name: string, value: string) => ({ name, mimeType: "application/x-pem-file", buffer: Buffer.from(value) });
  await page.route("**/api/v1/connections?*", (route) => route.fulfill({ json: {
    items: [connector], total: 1, filters: { q: "", tag: "", type: "", status: "" },
    options: { tags: [], types: [], statuses: [] },
  } }));
  await page.route("**/api/v1/connections/secure/credentials", async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("PUT");
    expect(route.request().postDataJSON()).toEqual({ certificate, private_key: privateKey });
    connector.status = "connected";
    await route.fulfill({ status: 204 });
  });

  await page.goto("/connexions");
  const card = page.getByRole("article", { name: "Secure inventory" });
  await card.getByRole("button", { name: "Set up access" }).click();
  const dialog = page.getByRole("dialog", { name: "Set up access for Secure inventory" });
  const key = dialog.getByLabel("Private key", { exact: true });
  const next = dialog.getByRole("button", { name: "Continue" });
  await dialog.getByLabel("Client certificate", { exact: true }).setInputFiles(file("client.pem", certificate));
  await key.setInputFiles(file("key.pem", "x".repeat(16 * 1024 + 1)));
  await next.click();
  await expect(key).toBeVisible();
  await key.setInputFiles(file("key.pem", privateKey));
  await next.click();
  await expect(dialog.getByRole("heading", { name: "Review your access" })).toBeFocused();
  await dialog.getByRole("button", { name: "Back" }).click();
  await expect(key).toBeVisible();
  await next.click();
  await dialog.getByRole("button", { name: "Verify and save" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(card.getByRole("button", { name: "Enable" })).toBeVisible();
  await expect(card.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
});

test("a user creates, configures, edits and deletes a private MCP", async ({ page }) => {
  await seed(page, "user");
  const endpoint = "https://notes.example.test/mcp";
  const unapprovedEndpoint = "https://unapproved.example.test/mcp";
  const originError = "This MCP server address is not approved. Use an approved address or ask your platform administrator to allow it.";
  const replacementEndpoint = "https://notes.example.test/team/mcp";
  const tokenUrl = "https://identity.example.test/token";
  const id = "private-d3adb33f";
  const name = "My notes";
  const connector: Connector = {
    id, label: name, description: "", tags: [], active_count: null, private_connector: true,
    globally_enabled: true, enabled: false, status: "disconnected", credential_mode: "personal",
    authentication_method: "oauth",
  };
  let published = false;
  let revision = 1;
  let currentEndpoint = endpoint;
  let authentication: Draft["authentication"] = { method: "oauth", scope: "personal", token_url: tokenUrl };
  const draft = (): Draft => ({
    id, label: connector.label, namespace: "notes-d3adb33f", profile_id: "", archived: false,
    description: connector.description, tags: connector.tags, allowed_tools: [{ name: "read_note" }], endpoint: currentEndpoint,
    enabled: true, revision, authentication,
  });
  await page.route("**/api/v1/connections?*", (route) => route.fulfill({ json: {
    items: published ? [connector] : [], total: published ? 1 : 0,
    filters: { q: "", tag: "", type: "", status: "" }, options: { tags: [], types: [], statuses: [] },
  } }));
  await page.route("**/api/v1/private-connectors", async (route) => {
    assertWrite(route);
    expect(route.request().method()).toBe("POST");
    if (route.request().postDataJSON().endpoint === unapprovedEndpoint) {
      await route.fulfill({ status: 422, json: { code: "endpoint_origin_not_approved", detail: originError } });
      return;
    }
    const body = route.request().postDataJSON();
    expect(body).toEqual({
      endpoint, label: name, description: "", tags: ["personal"], icon: null, allowed_tools: [{ name: "read_note" }],
      authentication: { method: "oauth", scope: "personal", token_url: tokenUrl },
    });
    connector.tags = body.tags;
    published = true;
    await route.fulfill({ status: 201, json: draft() });
  });
  await page.route(`**/api/v1/private-connectors/${id}*`, async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      await route.fulfill({ json: draft() });
      return;
    }
    assertWrite(route);
    if (request.method() === "PUT") {
      const body = request.postDataJSON();
      expect(body).toMatchObject({
        label: "Renamed notes", description: "", tags: [], icon: null, allowed_tools: [{ name: "read_note" }], expected_revision: 1,
        connection: { endpoint: replacementEndpoint, use_deployment_profile: false }, reset_access: true,
      });
      expect(body.connection.authentication ?? null).toBeNull();
      connector.label = "Renamed notes";
      connector.tags = body.tags;
      connector.enabled = false;
      connector.status = "connected";
      connector.credential_mode = "anonymous";
      connector.authentication_method = null;
      currentEndpoint = body.connection.endpoint;
      authentication = null;
      revision += 1;
      await route.fulfill({ json: draft() });
      return;
    }
    expect(request.method()).toBe("DELETE");
    expect(new URL(request.url()).searchParams.get("expected_revision")).toBe("2");
    published = false;
    await route.fulfill({ status: 204 });
  });
  await page.route(`**/api/v1/connections/${id}/credentials`, async (route) => {
    assertWrite(route);
    expect(route.request().postDataJSON()).toEqual({ client_id: "personal-id", client_secret: "personal-secret-fixture" });
    connector.status = "connected";
    await route.fulfill({ status: 204 });
  });
  await page.route(`**/api/v1/connections/${id}/state`, async (route) => {
    assertWrite(route);
    expect(route.request().postDataJSON()).toEqual({ enabled: true });
    connector.enabled = true;
    await route.fulfill({ status: 204 });
  });

  await page.goto("/connexions");
  await expect(page.getByRole("link", { name: "Administration" })).toHaveCount(0);
  const add = page.getByRole("button", { name: "Add private MCP" });
  await add.click();
  const editor = page.getByRole("dialog", { name: "Add private MCP" });
  const next = editor.getByRole("button", { name: "Continue" });
  await expect(editor.getByLabel("Portal identifier")).toHaveCount(0);
  await expect(editor.getByLabel("Tool name prefix")).toHaveCount(0);
  await expect(editor.getByLabel("Tags, one per line")).toHaveValue("personal");
  await editor.getByLabel("Display name").fill(name);
  const endpointInput = editor.getByLabel("MCP endpoint");
  const portal = new URL(page.url()).origin;
  await endpointInput.fill(`${portal}/`);
  await expect(editor.getByRole("alert")).toHaveText(portalEndpointError);
  await next.click();
  await expect(editor.getByRole("heading", { name: "Identify the server" })).toBeVisible();
  await endpointInput.fill(`${portal}/mcp`);
  await expect(editor.getByRole("alert")).toHaveCount(0);
  await endpointInput.fill(unapprovedEndpoint);
  await next.click();
  await editor.getByLabel("Authentication method").selectOption("oauth");
  await expect(editor.getByText("Shared by the organization")).toHaveCount(0);
  await expect(editor.getByLabel("Client secret")).toHaveCount(0);
  await editor.getByLabel("Token endpoint URL").fill(tokenUrl);
  await next.click();
  await editor.getByRole("button", { name: "Add selector" }).click();
  await editor.getByLabel("Tool name or names").fill("read_note");
  await next.click();
  await expect(editor.getByText("This MCP is available only to you.", { exact: false })).toBeVisible();
  const save = editor.getByRole("button", { name: "Save MCP" });
  await save.click();
  await expect(endpointInput).toBeFocused();
  await expect(endpointInput).toHaveValue(unapprovedEndpoint);
  await expect(endpointInput).toHaveAttribute("aria-invalid", "true");
  await expect(editor.getByRole("alert")).toHaveText(originError);
  expect(await endpointInput.evaluate((input: HTMLInputElement) => input.validity.valid)).toBe(true);
  await expect(editor.getByLabel("Display name")).toHaveValue(name);
  await endpointInput.fill(endpoint);
  await expect(editor.getByRole("alert")).toHaveCount(0);
  await next.click();
  await expect(editor.getByLabel("Token endpoint URL")).toHaveValue(tokenUrl);
  await next.click();
  await expect(editor.getByLabel("Tool name or names")).toHaveValue("read_note");
  await next.click();
  await save.click();

  const card = page.getByRole("article", { name });
  await expect(card.getByText("Private", { exact: true })).toBeVisible();
  await expect(card.getByRole("button", { name: "personal", exact: true })).toBeVisible();
  await expect(card.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await card.getByRole("button", { name: "Set up access" }).click();
  const access = page.getByRole("dialog", { name: `Set up access for ${name}` });
  await access.getByLabel("Client ID", { exact: true }).fill("personal-id");
  await access.getByLabel("Client secret", { exact: true }).fill("personal-secret-fixture");
  await access.getByRole("button", { name: "Continue" }).click();
  await access.getByRole("button", { name: "Verify and save" }).click();
  await expect(card.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await card.getByRole("button", { name: "Enable", exact: true }).click();
  await expect(card.getByRole("link", { name: "Explore tools" })).toBeVisible();

  await card.getByLabel(`More actions for ${name}`).click();
  await card.getByRole("button", { name: "Edit private MCP" }).click();
  const edit = page.getByRole("dialog", { name: `Edit ${name}` });
  await expect(edit.getByLabel("MCP endpoint")).toBeEditable();
  await expect(edit.getByLabel("Enabled in the catalog")).toHaveCount(0);
  await expect(edit.getByLabel("Portal identifier")).toHaveCount(0);
  await expect(edit.getByLabel("Tool name prefix")).toHaveCount(0);
  await expect(edit.getByLabel("Authentication method")).toHaveValue("oauth");
  await expect(edit.getByLabel("Tags, one per line")).toHaveValue("personal");
  await edit.getByLabel("Tags, one per line").clear();
  await edit.getByLabel("Display name").fill("Renamed notes");
  await edit.getByLabel("MCP endpoint").fill(replacementEndpoint);
  await edit.getByLabel("Authentication method").selectOption("none");
  await edit.getByRole("checkbox", { name: "Reset existing access" }).check();
  await edit.getByRole("button", { name: "Save MCP" }).click();

  const renamed = page.getByRole("article", { name: "Renamed notes" });
  await expect(renamed.getByRole("button", { name: "personal", exact: true })).toHaveCount(0);
  await expect(renamed.getByRole("link", { name: "Explore tools" })).toHaveCount(0);
  await expect(renamed.getByRole("button", { name: "Enable", exact: true })).toBeVisible();
  const menu = renamed.getByLabel("More actions for Renamed notes");
  await menu.click();
  await renamed.getByRole("button", { name: "Delete private MCP" }).click();
  const confirm = page.getByRole("dialog", { name: "Delete Renamed notes?" });
  await confirm.getByRole("button", { name: "Cancel" }).click();
  await expect(menu).toBeFocused();
  await menu.click();
  await renamed.getByRole("button", { name: "Delete private MCP" }).click();
  await confirm.getByRole("button", { name: "Delete private MCP" }).click();
  await expect(renamed).toHaveCount(0);
  await expect(add).toBeFocused();
});
