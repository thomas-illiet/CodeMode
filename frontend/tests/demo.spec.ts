import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

async function signIn(page: Page, username: "alice" | "bob" | "admin") {
  await page.goto("/");
  await page.getByRole("link", { name: "Sign in with OIDC", exact: true }).click();
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(`demo-${username}`);
  await page.locator("#kc-login").click();
  await expect(page.getByRole("heading", { name: "My connections" })).toBeVisible();
}

test("a service account owns its connections and authenticates an MCP client", async ({ page, browser }) => {
  const login = `inventory-service-${Date.now()}`;
  const label = `Inventory service ${Date.now()}`;
  const accounts = "/api/v1/admin/service-accounts";
  await signIn(page, "admin");
  await page.goto("/administration/service-accounts");
  const operator = await browser.newContext({ viewport: { width: 390, height: 844 } });
  try {
    await page.getByRole("button", { name: "Create service account", exact: true }).click();
    const creation = page.getByRole("dialog", { name: "Create service account" });
    await creation.getByLabel("Login", { exact: true }).fill(login);
    await creation.getByLabel("Display name", { exact: true }).fill(label);
    await creation.getByRole("button", { name: "Create service account", exact: true }).click();
    const created = page.getByRole("dialog", { name: "Service account created" });
    const secret = created.getByLabel(`Password for ${login}`);
    const password = await secret.innerText();
    await expect(created.getByRole("button", { name: "Copy password" })).toBeVisible();
    await created.getByRole("button", { name: "Done" }).click();
    await expect(secret).toHaveCount(0);
    const service = await operator.newPage();
    await service.goto("/administration/service-accounts");
    await expect(service.getByRole("link", { name: "Sign in with OIDC", exact: true })).toBeVisible();
    const loginField = service.getByLabel("Login", { exact: true });
    const passwordField = service.getByLabel("Password", { exact: true });
    const signInButton = service.getByRole("button", { name: "Sign in", exact: true });
    await loginField.fill(login);
    await passwordField.fill("incorrect");
    await signInButton.click();
    await expect(service.getByRole("alert")).toBeVisible();
    await passwordField.fill(password);
    await signInButton.click();
    await expect(service.getByRole("heading", { name: "My connections" })).toBeVisible();
    await expect(service.getByRole("link", { name: "Administration" })).toHaveCount(0);

    const inventory = service.getByRole("article", { name: "Demo inventory", exact: true });
    await inventory.getByRole("button", { name: "Enable", exact: true }).click();
    await inventory.getByRole("link", { name: "Explore tools" }).click();
    const asset = service.getByRole("article", { name: "inventory___get_asset" });
    await expect(asset.getByText("Available", { exact: true })).toBeVisible();
    await expect(asset.getByRole("button")).toHaveCount(0);

    const session = await (await service.request.get("/api/v1/session")).json();
    const tokens = "/api/v1/mcp-tokens";
    const list = await (await service.request.get(tokens)).json();
    const issued = await service.request.post(tokens, {
      headers: { Origin: new URL(service.url()).origin, "X-CSRF-Token": session.csrf_token },
      data: { label: "Inventory test client" },
    });
    expect(issued.status()).toBe(201);
    const { token } = await issued.json();
    const initialization = await service.request.post(list.mcp_url, {
      headers: { Accept: "application/json, text/event-stream", Authorization: `Bearer ${token}` },
      data: {
        jsonrpc: "2.0", id: 1, method: "initialize",
        params: {
          protocolVersion: "2025-11-25", capabilities: {},
          clientInfo: { name: "service-account-browser-test", version: "1.0" },
        },
      },
    });
    expect(initialization.status()).toBe(200);
    await service.getByRole("button", { name: "Sign out" }).click();
    await expect(service.getByRole("heading", { name: "Sign in to Code Mode" })).toBeVisible();
  } finally {
    await operator.close();
    const directory = await (await page.request.get(accounts, { params: { q: login } })).json();
    if (directory.items.length) {
      const session = await (await page.request.get("/api/v1/session")).json();
      const deleted = await page.request.delete(`${accounts}/${directory.items[0].id}`, {
        headers: { Origin: new URL(page.url()).origin, "X-CSRF-Token": session.csrf_token },
      });
      expect(deleted.status()).toBe(204);
    }
  }
});

test("user signs in through Keycloak and manages a one-time MCP token", async ({ page }) => {
  await signIn(page, "alice");
  await expect(page.getByRole("link", { name: "Administration" })).toHaveCount(0);
  expect((await page.request.get("/api/v1/admin/users")).status()).toBe(403);
  expect((await page.request.get("/api/v1/usage?scope=global")).status()).toBe(403);
  await page.getByRole("link", { name: "My usage" }).click();
  await expect(page.getByRole("heading", { name: "My usage" })).toBeVisible();
  await expect(page.getByText("Upstream calls", { exact: true })).toBeVisible();
  await page.goto("/administration/users");
  await expect(page.getByRole("heading", { name: "Administration access required" })).toBeVisible();
  await page.getByRole("link", { name: "Back to connections" }).click();
  const jira = page.getByRole("article", { name: "Jira Cloud", exact: true });
  await expect(jira).toBeVisible();
  const addToken = jira.getByRole("button", { name: "Add token" });
  if (await addToken.isVisible()) {
    await addToken.click();
  } else {
    await jira.getByLabel("More actions for Jira Cloud").click();
    await jira.getByRole("button", { name: "Replace token" }).click();
  }
  const connectionDialog = page.getByRole("dialog");
  await connectionDialog.getByLabel("Access token").fill("demo-jira-alice");
  await connectionDialog.getByRole("button", { name: "Save token" }).click();
  await expect(page.getByText("Connection token saved.")).toBeVisible();
  const enableJira = jira.getByRole("button", { name: "Enable", exact: true });
  const exploreJira = jira.getByRole("link", { name: "Explore tools" });
  await expect(enableJira.or(exploreJira)).toBeVisible();
  if (await enableJira.isVisible()) await enableJira.click();
  await exploreJira.click();
  const toolStatus = page.getByRole("combobox", { name: "Tool status" });
  await expect(toolStatus).toHaveValue("available");
  await expect(page).not.toHaveURL(/[?&]status=/);
  const ticket = page.getByRole("region", { name: "Available tools" })
    .getByRole("article", { name: "jira___get_ticket" });
  await expect(ticket.getByText("Available", { exact: true })).toBeVisible();
  await expect(ticket.getByRole("button")).toHaveCount(0);
  const account = page.getByRole("region", { name: "Excluded tools" })
    .getByRole("article", { name: "jira___get_account" });
  await expect(account).toHaveCount(0);
  await toolStatus.selectOption("excluded");
  await expect(page).toHaveURL(/[?&]status=excluded/);
  await expect(ticket).toHaveCount(0);
  await expect(account.getByText("Not in the catalog allowlist")).toBeVisible();
  await expect(account.getByRole("button")).toHaveCount(0);
  await toolStatus.selectOption("all");
  await expect(page).toHaveURL(/[?&]status=all/);
  await expect(ticket).toBeVisible();
  await expect(account).toBeVisible();
  await toolStatus.selectOption("available");
  await expect(page).not.toHaveURL(/[?&]status=/);
  await expect(ticket).toBeVisible();
  await expect(account).toHaveCount(0);
  await page.getByRole("link", { name: "Connections", exact: true }).click();
  await page.getByLabel("Search MCPs").fill("demo inventory");
  await expect(page).toHaveURL(/q=demo\+inventory/);
  const inventory = page.getByRole("article", { name: "Demo inventory", exact: true });
  const enableInventory = inventory.getByRole("button", { name: "Enable", exact: true });
  const exploreInventory = inventory.getByRole("link", { name: "Explore tools" });
  await expect(enableInventory.or(exploreInventory)).toBeVisible();
  const inventoryWasDisabled = await enableInventory.isVisible();
  try {
    if (!inventoryWasDisabled) {
      await inventory.getByLabel("More actions for Demo inventory").click();
      await inventory.getByRole("button", { name: "Disable connection" }).click();
      await expect(enableInventory).toBeVisible();
    }
    await expect(exploreInventory).toHaveCount(0);
    await enableInventory.click();
    await exploreInventory.click();
    await expect(page.getByRole("heading", { name: "Tools for Demo inventory" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "inventory___get_asset" })).toBeVisible();
  } finally {
    await page.goto("/connexions?q=demo+inventory");
    await expect(enableInventory.or(exploreInventory)).toBeVisible();
    if (inventoryWasDisabled && await exploreInventory.isVisible()) {
      await inventory.getByLabel("More actions for Demo inventory").click();
      await inventory.getByRole("button", { name: "Disable connection" }).click();
      await expect(enableInventory).toBeVisible();
    } else if (!inventoryWasDisabled && await enableInventory.isVisible()) {
      await enableInventory.click();
      await expect(exploreInventory).toBeVisible();
    }
  }
  await page.getByRole("link", { name: "MCP tokens" }).click();
  const label = `Browser verification ${Date.now()}`;
  await page.getByLabel("Token label").fill(label);
  await page.getByRole("button", { name: "Generate token" }).click();
  const dialog = page.getByRole("dialog", { name: "Your token is ready" });
  await expect(dialog.getByLabel("New MCP token")).toBeVisible();
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(page.getByLabel("New MCP token")).toHaveCount(0);
  await page.getByRole("button", { name: `Revoke ${label}` }).click();
  await page.getByRole("dialog", { name: `Revoke ${label}?` })
    .getByRole("button", { name: "Revoke token", exact: true }).click();
  const tokenRow = page.getByRole("row").filter({
    has: page.getByRole("rowheader", { name: label, exact: true }),
  });
  await expect(tokenRow.getByText("Revoked", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to Code Mode" })).toBeVisible();
});

test("administrator manages roles and publishes a connector from a typed URL", async ({ page }) => {
  await signIn(page, "admin");
  const session = await (await page.request.get("/api/v1/session")).json();
  const refused = await page.request.patch(`/api/v1/admin/users/${session.user.id}/role`, {
    headers: {
      Origin: new URL(page.url()).origin,
      "X-CSRF-Token": session.csrf_token,
    },
    data: { role: "user" },
  });
  expect(refused.status()).toBe(409);

  await page.goto("/administration/users");
  const alice = page.getByRole("rowheader", { name: /alice@example\.test/i });
  await expect(alice).toBeVisible();
  await page.getByLabel("Search accounts").fill("bob");
  await expect(alice).toHaveCount(0);
  const bob = page.getByRole("row").filter({
    has: page.getByRole("rowheader", { name: /bob/i }),
  });
  await bob.getByLabel(/More actions for/).click();
  await bob.getByRole("button", { name: "Make administrator" }).click();
  try {
    await expect(bob.getByRole("cell", { name: "Administrator" })).toBeVisible();
  } finally {
    await bob.getByLabel(/More actions for/).click();
    await bob.getByRole("button", { name: "Remove admin role" }).click();
    await expect(bob.getByRole("cell", { name: "User", exact: true })).toBeVisible();
  }

  await page.getByRole("link", { name: "MCP catalog" }).click();
  const id = `browser-inventory-${Date.now()}`;
  const label = `Browser inventory ${id.split("-").at(-1)}`;
  const url = "http://inventory-custom:8080/mcp";
  await page.getByRole("button", { name: "Add MCP" }).click();
  const editor = page.getByRole("dialog");
  const endpoint = editor.getByLabel("MCP endpoint", { exact: true });
  const portal = new URL(page.url());
  portal.protocol = "https:";
  await endpoint.fill(portal.origin);
  await expect(editor.getByRole("alert")).toContainText("This is the Code Mode portal URL.");
  await endpoint.fill("https://unapproved.invalid/mcp");
  await editor.getByLabel("Portal identifier").fill(id);
  await editor.getByLabel("Tool name prefix").fill(id);
  await editor.getByLabel("Display name").fill(label);
  const iconPicker = editor.getByRole("button", { name: /^MCP icon\b/ });
  const iconSearch = editor.getByRole("searchbox", { name: "Search icons" });
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await expect(iconSearch).toBeHidden();
  await iconPicker.click();
  await iconSearch.fill("termI");
  await expect(editor.getByRole("button", { name: "Shield", exact: true })).toBeHidden();
  await editor.getByRole("button", { name: "Terminal", exact: true }).click();
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Terminal/);
  await expect(iconSearch).toBeHidden();
  const next = editor.getByRole("button", { name: "Continue" });
  await next.click();
  await next.click();
  await editor.getByRole("button", { name: "Add selector" }).click();
  await editor.getByLabel("Tool name or names").fill("get_asset");
  await next.click();
  await editor.getByRole("button", { name: "Save MCP" }).click();
  await expect(editor.getByRole("alert")).toContainText("This MCP server address is not approved.");
  await expect(endpoint).toBeFocused();
  await expect(editor.getByLabel("Display name")).toHaveValue(label);
  await endpoint.fill(url);
  await next.click();
  await next.click();
  await next.click();
  await editor.getByRole("button", { name: "Save MCP" }).click();
  const row = page.getByRole("listitem").filter({
    has: page.getByRole("heading", { name: label, exact: true }),
  });
  await expect(row.getByText("Disabled", { exact: true })).toBeVisible();
  const actions = row.getByLabel(`More actions for ${label}`);
  try {
    await expect(row.locator(".catalog-mark")).toHaveAttribute("data-icon", "terminal");
    await actions.click();
    await row.getByRole("button", { name: `Test ${label}` }).click();
    await expect(row.getByText("Connection verified. 1 approved tool found.")).toBeVisible();
    await actions.click();
    await row.getByRole("button", { name: `Edit ${label}` }).click();
    await expect(endpoint).toHaveValue(url);
    await expect(endpoint).toBeEditable();
    await expect(editor.getByLabel("Portal identifier")).toHaveValue(id);
    await expect(editor.getByLabel("Tool name prefix")).toHaveValue(id);
    const newPrefix = `browser-revised-${id.split("-").at(-1)}`;
    await editor.getByLabel("Tool name prefix").fill(newPrefix);
    await expect(editor.getByRole("checkbox", { name: "Reset existing access" })).toHaveCount(0);
    await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Terminal/);
    await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
    await iconPicker.click();
    await expect(editor.getByRole("button", { name: "Terminal", exact: true })).toHaveAttribute("aria-pressed", "true");
    await editor.getByRole("button", { name: "Code", exact: true }).click();
    await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
    await editor.getByLabel("Enabled in the catalog").check();
    await editor.getByRole("button", { name: "Save MCP" }).click();
    await expect(row.getByText("Enabled", { exact: true })).toBeVisible();
    await expect(row.locator(".catalog-mark")).toHaveAttribute("data-icon", "code");
    await actions.click();
    await row.getByRole("button", { name: `Test ${label}` }).click();
    await expect(row.getByText(`${newPrefix}___get_asset`, { exact: true })).toBeVisible();
  } finally {
    await actions.click();
    await row.getByRole("button", { name: `Delete ${label}` }).click();
    await page.getByRole("dialog", { name: `Delete ${label}?` }).getByRole("button", { name: "Delete MCP" }).click();
    await expect(row).toHaveCount(0);
  }
});

test("administrator opens catalog diagnostics and the account directory", async ({ page }) => {
  await signIn(page, "admin");
  await page.getByRole("link", { name: "Administration" }).click();
  await expect(page.getByRole("heading", { name: "MCP catalog" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Deployment profiles" })).toHaveCount(0);
  await page.getByRole("button", { name: "User connections for Jira Cloud" }).click();
  const dialog = page.getByRole("dialog", { name: "User connections for Jira Cloud" });
  await expect(dialog.getByLabel("Search users")).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("link", { name: "Users", exact: true }).click();
  const search = page.getByRole("searchbox", { name: "Search accounts" });
  await expect(page.getByRole("rowheader", { name: /bob@example\.test/i })).toBeVisible();
  await search.fill("alice");
  await expect(page.getByRole("rowheader", { name: /alice@example\.test/i })).toBeVisible();
  await expect(page.getByRole("rowheader", { name: /bob@example\.test/i })).toHaveCount(0);
  await search.fill("");
  await expect(page.getByRole("rowheader", { name: /bob@example\.test/i })).toBeVisible();
});

test("a member configures a private MCP in their own catalog", async ({ page, browser, baseURL }) => {
  await signIn(page, "alice");
  const label = `Private browser inventory ${Date.now()}`;
  const endpointUrl = "http://inventory-custom:8080/mcp";
  await page.getByRole("button", { name: "Add private MCP" }).click();
  const editor = page.getByRole("dialog", { name: "Add private MCP" });
  const next = editor.getByRole("button", { name: "Continue" });
  await editor.getByLabel("MCP endpoint").fill(endpointUrl);
  await editor.getByLabel("Display name").fill(label);
  const iconPicker = editor.getByRole("button", { name: /^MCP icon\b/ });
  const iconSearch = editor.getByRole("searchbox", { name: "Search icons" });
  await expect(iconSearch).toBeHidden();
  await iconPicker.click();
  await iconSearch.fill("SQL");
  await editor.getByRole("button", { name: "Database", exact: true }).click();
  await expect(iconPicker).toHaveAccessibleName(/MCP icon.*Database/);
  await expect(iconPicker).toHaveAttribute("aria-expanded", "false");
  await next.click();
  await expect(editor.getByLabel("Authentication method")).toHaveValue("none");
  await next.click();
  await editor.getByRole("button", { name: "Add selector" }).click();
  await editor.getByLabel("Tool name or names").fill("get_asset");
  await next.click();
  await editor.getByRole("button", { name: "Save MCP" }).click();

  const renamed = `${label} updated`;
  let currentLabel = label;
  const card = (name: string) => page.getByRole("article", { name, exact: true });
  await expect(card(label).getByText("Private", { exact: true })).toBeVisible();
  try {
    await expect(card(label).getByRole("button", { name: "personal", exact: true })).toBeVisible();
    const tagFilter = page.getByRole("combobox", { name: "Tag", exact: true });
    await tagFilter.selectOption("personal");
    await expect(page).toHaveURL(/tag=personal/);
    await expect(card(label)).toBeVisible();
    await expect(card("Demo inventory")).toHaveCount(0);
    await tagFilter.selectOption("");
    await expect(card(label).locator(".connection-icon")).toHaveAttribute("data-icon", "database");
    await expect(card(label).getByRole("link", { name: "Explore tools" })).toHaveCount(0);
    await card(label).getByLabel(`More actions for ${label}`).click();
    await card(label).getByRole("button", { name: "Test connection" }).click();
    await expect(card(label).getByText("Connection verified.")).toBeVisible();

    const listing = await page.request.get("/api/v1/private-connectors");
    expect(listing.ok()).toBe(true);
    const definition = (await listing.json()).items.find((item: { label: string }) => item.label === label);
    expect(definition).toBeDefined();
    expect(definition.tags).toEqual(["personal"]);
    const bob = await browser.newPage({ baseURL });
    try {
      await signIn(bob, "bob");
      await expect(bob.getByRole("article", { name: "Demo inventory", exact: true })).toBeVisible();
      await expect(bob.getByRole("article", { name: label, exact: true })).toHaveCount(0);
      expect((await bob.request.get(`/api/v1/private-connectors/${definition.id}`)).status()).toBe(404);
      expect((await bob.request.get("/api/v1/admin/user-connectors")).status()).toBe(403);
    } finally {
      await bob.close();
    }

    await card(label).getByRole("button", { name: "Enable", exact: true }).click();
    await card(label).getByRole("link", { name: "Explore tools" }).click();
    const toolName = `${definition.namespace}___get_asset`;
    await expect(page.getByRole("heading", { name: toolName, exact: true })).toBeVisible();
    const toolCard = page.getByRole("article", { name: toolName });
    await expect(toolCard.getByText("Available", { exact: true })).toBeVisible();
    await expect(toolCard.getByRole("button")).toHaveCount(0);
    const admin = await browser.newPage({ baseURL });
    try {
      await signIn(admin, "admin");
      await admin.getByRole("link", { name: "Administration" }).click();
      const ownership = admin.getByRole("combobox", { name: "MCP ownership" });
      await expect(ownership).toHaveValue("shared");
      await expect(admin.getByRole("heading", { name: label, exact: true })).toHaveCount(0);
      await ownership.selectOption({ label: "User MCPs" });
      const row = admin.getByRole("listitem").filter({
        has: admin.getByRole("heading", { name: label, exact: true }),
      });
      await expect(row.getByText("alice@example.test", { exact: false })).toBeVisible();
      await expect(row.getByText("Enabled", { exact: true })).toBeVisible();
      expect((await admin.request.get(`/api/v1/private-connectors/${definition.id}`)).status()).toBe(404);
      await row.getByRole("button", { name: `Edit ${label}` }).click();
      const adminEditor = admin.getByRole("dialog", { name: `Edit ${label}` });
      await adminEditor.getByLabel("Description").fill("Updated by the portal administrator");
      await adminEditor.getByRole("button", { name: "Save MCP" }).click();
      await expect(adminEditor).toHaveCount(0);
      await expect(row.getByText("Updated by the portal administrator")).toBeVisible();
      await expect(row.getByText("Enabled", { exact: true })).toBeVisible();
    } finally {
      await admin.close();
    }
    await page.getByRole("link", { name: "Back to connections" }).click();
    await expect(card(label).getByText("Updated by the portal administrator")).toBeVisible();
    await card(label).getByLabel(`More actions for ${label}`).click();
    await card(label).getByRole("button", { name: "Edit private MCP" }).click();
    const edit = page.getByRole("dialog", { name: `Edit ${label}` });
    await expect(edit.getByLabel("MCP endpoint")).toHaveValue(endpointUrl);
    await expect(edit.getByLabel("MCP endpoint")).toBeEditable();
    await edit.getByLabel("Display name").fill(renamed);
    const replacementEndpoint = "http://jira:8080/mcp";
    await edit.getByLabel("MCP endpoint").fill(replacementEndpoint);
    await edit.getByLabel("Authentication method").selectOption("bearer");
    await edit.getByLabel("Tool name or names").fill("get_ticket");
    await edit.getByRole("checkbox", { name: "Reset existing access" }).check();
    await edit.getByRole("button", { name: "Save MCP" }).click();
    await expect(card(renamed)).toBeVisible();
    currentLabel = renamed;
    await expect(card(renamed).getByRole("link", { name: "Explore tools" })).toHaveCount(0);
    await card(renamed).getByRole("button", { name: "Set up access" }).click();
    const access = page.getByRole("dialog", { name: `Set up access for ${renamed}` });
    await access.getByLabel("Access token").fill("demo-jira-alice");
    await access.getByRole("button", { name: "Continue" }).click();
    await access.getByRole("button", { name: "Verify and save" }).click();
    await card(renamed).getByRole("button", { name: "Enable", exact: true }).click();
    await card(renamed).getByRole("link", { name: "Explore tools" }).click();
    const replacementToolName = `${definition.namespace}___get_ticket`;
    await expect(page.getByRole("heading", { name: replacementToolName, exact: true })).toBeVisible();
    const replacementToolCard = page.getByRole("article", { name: replacementToolName });
    await expect(replacementToolCard.getByText("Available", { exact: true })).toBeVisible();
    await expect(replacementToolCard.getByRole("button")).toHaveCount(0);
    await expect(page.getByRole("heading", { name: toolName, exact: true })).toHaveCount(0);
  } finally {
    await page.goto("/connexions");
    await card(currentLabel).getByLabel(`More actions for ${currentLabel}`).click();
    await card(currentLabel).getByRole("button", { name: "Delete private MCP" }).click();
    await page.getByRole("dialog", { name: `Delete ${currentLabel}?` }).getByRole("button", { name: "Delete private MCP" }).click();
    await expect(card(currentLabel)).toHaveCount(0);
  }
});
