import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import type { components } from "../src/api/schema";

type User = components["schemas"]["UserView"];
type Connector = components["schemas"]["ConnectorViewResponse"];

const created = "2026-01-01T12:00:00Z";
const csrf = "synthetic-mobile-csrf";
const admin: User = {
  id: "00000000-0000-4000-8000-000000000101",
  display_name: "Synthetic Owner With An Unusually Long Display Name",
  email: "owner@example.test",
  role: "admin",
  suspended: false,
  created_at: created,
};
const member: User = {
  ...admin,
  id: "00000000-0000-4000-8000-000000000102",
  display_name: "Synthetic Account For Distributed Inventory Operations",
  email: "the-synthetic-account-with-a-deliberately-long-unbroken-email@example.test",
  role: "user",
};
const connector: Connector = {
  id: "inventory",
  label: "Inventory Workspace For Distributed Service Ownership",
  description: "Browse the inventory for this workspace.",
  private_connector: false,
  credential_mode: "personal",
  globally_enabled: true,
  enabled: true,
  status: "connected",
  active_count: 7,
  icon: null,
  tags: ["Inventory", "Service ownership"],
};
const toolName = "inventory___get_inventory_with_a_deliberately_long_identifier";
const tokenLabel = "Inventory workspace token for a mobile client";
const longEndpoint = `https://gateway.example.test/${"mcp-endpoint-".repeat(12)}`;
const config = JSON.stringify({ mcp: { server: longEndpoint } }, null, 2);

async function seedMobilePortal(page: Page) {
  await page.route("**/api/v1/session", (route) => route.fulfill({
    json: { user: admin, csrf_token: csrf, login_url: "/auth/login" },
  }));
  await page.route(/\/api\/v1\/connections(?:\?.*)?$/, (route) => route.fulfill({
    json: {
      items: [connector],
      total: 1,
      filters: { q: "", tag: "", type: "", status: "" },
      options: { tags: [], types: [], statuses: [] },
    },
  }));
  await page.route(/\/api\/v1\/connections\/inventory\/tools(?:\?.*)?$/, async (route) => {
    expect(new URL(route.request().url()).searchParams.get("status")).toBe("available");
    await route.fulfill({ json: {
      connector,
      status: "ready",
      total: 1,
      available_total: 1,
      excluded_total: 0,
      query: "",
      page: 1,
      page_count: 1,
      items: [{
        discovery_id: "mobile-inventory-tool",
        name: toolName,
        description: "Read approved inventory data.",
        status: "available",
        exclusion_reasons: [],
        redacted: false,
        input_schema: { text: config, truncated: false },
        output_schema: null,
      }],
    } });
  });
  await page.route("**/api/v1/mcp-tokens", (route) => route.fulfill({
    json: {
      items: [{
        id: "00000000-0000-4000-8000-000000000103",
        label: tokenLabel,
        created_at: created,
        expires_at: "2099-01-01T12:00:00Z",
        revoked_at: null,
      }],
      mcp_url: longEndpoint,
      opencode_v1: config,
      opencode_v2: config,
    },
  }));
}

async function expectPageFits(page: Page) {
  await expect.poll(() => page.evaluate(() => {
    const root = document.documentElement;
    return root.scrollWidth - root.clientWidth;
  })).toBeLessThanOrEqual(1);
}

async function expectActionFits(action: Locator) {
  await expect(action).toBeVisible();
  await expect.poll(() => action.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    let left = 0;
    let right = document.documentElement.clientWidth;
    for (let parent = element.parentElement; parent; parent = parent.parentElement) {
      if (getComputedStyle(parent).overflowX === "visible") continue;
      const start = parent.getBoundingClientRect().left + parent.clientLeft;
      left = Math.max(left, start);
      right = Math.min(right, start + parent.clientWidth);
    }
    return bounds.left >= left - 1 && bounds.right <= right + 1;
  })).toBe(true);
}

/** Measures the header and search gutters after checking their visual order. */
async function directoryLayout(page: Page, title: string, action: string, search: string) {
  const heading = page.getByRole("heading", { name: title, exact: true });
  const button = page.getByRole("button", { name: action, exact: true });
  const searchbox = page.getByRole("searchbox", { name: search, exact: true });
  await expect(heading).toBeVisible();
  await expectActionFits(button);
  await expect(searchbox).toBeVisible();
  const [headingBox, buttonBox, searchBox] = await Promise.all([
    heading.boundingBox(), button.boundingBox(), searchbox.boundingBox(),
  ]);
  if (!headingBox || !buttonBox || !searchBox) throw new Error("Directory header is not laid out");

  expect(buttonBox.x).toBeGreaterThanOrEqual(headingBox.x + headingBox.width);
  expect(buttonBox.y).toBeLessThan(headingBox.y + headingBox.height);
  expect(buttonBox.y + buttonBox.height).toBeGreaterThan(headingBox.y);
  expect(searchBox.y).toBeGreaterThan(buttonBox.y + buttonBox.height);
  await expectPageFits(page);
  return { titleStart: headingBox.x, actionEnd: buttonBox.x + buttonBox.width, searchStart: searchBox.x };
}

/** Measures an account directory's search field and result count. */
async function accountFilterLayout(page: Page, search: string, mobile: boolean) {
  const searchbox = page.getByRole("searchbox", { name: search, exact: true });
  const count = page.getByRole("status").filter({ hasText: /^0 accounts$/ });
  await expect(searchbox).toBeVisible();
  await expect(count).toBeVisible();
  const [field, result] = await Promise.all([searchbox.boundingBox(), count.boundingBox()]);
  if (!field || !result) throw new Error("Account filters are not laid out");

  if (mobile) {
    expect(result.y).toBeGreaterThan(field.y + field.height);
    expect(result.x + result.width).toBeCloseTo(field.x + field.width, 0);
  } else {
    expect(result.x).toBeGreaterThan(field.x + field.width);
    expect(result.y + result.height / 2).toBeCloseTo(field.y + field.height / 2, 0);
  }
  await expectPageFits(page);
  return { start: field.x, width: field.width, resultEnd: result.x + result.width };
}

test("account directories align their headers and search at desktop and mobile widths", async ({ page }) => {
  await seedMobilePortal(page);
  await page.route(/\/api\/v1\/admin\/connectors(?:\?.*)?$/, (route) => route.fulfill({
    json: { items: [], profiles: [] },
  }));
  await page.route(/\/api\/v1\/admin\/service-accounts(?:\?.*)?$/, (route) => route.fulfill({
    json: { items: [], page: 1, page_count: 1, total: 0 },
  }));
  await page.route(/\/api\/v1\/admin\/users(?:\?.*)?$/, (route) => route.fulfill({
    json: { items: [], page: 1, page_count: 1, total: 0 },
  }));

  for (const width of [1200, 320]) {
    await page.setViewportSize({ width, height: 750 });
    await page.goto("/administration");
    const catalog = await directoryLayout(page, "MCP catalog", "Add MCP", "Search MCPs");
    await page.goto("/administration/service-accounts");
    const accounts = await directoryLayout(page, "Service accounts", "Create service account", "Search service accounts");

    expect(accounts.titleStart).toBeCloseTo(catalog.titleStart, 0);
    expect(accounts.actionEnd).toBeCloseTo(catalog.actionEnd, 0);
    expect(accounts.searchStart).toBeCloseTo(catalog.searchStart, 0);

    const serviceFilters = await accountFilterLayout(page, "Search service accounts", width === 320);
    await page.goto("/administration/users");
    const users = await accountFilterLayout(page, "Search accounts", width === 320);
    const usersTitle = await page.getByRole("heading", { name: "Users", exact: true }).boundingBox();
    if (!usersTitle) throw new Error("Users title is not laid out");

    expect(usersTitle.x).toBeCloseTo(accounts.titleStart, 0);
    expect(users.start).toBeCloseTo(serviceFilters.start, 0);
    expect(users.width).toBeCloseTo(serviceFilters.width, 0);
    expect(users.resultEnd).toBeCloseTo(accounts.actionEnd, 0);
  }

  const searchRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/v1/admin/users" && url.searchParams.get("q") === "inventory";
  });
  await page.getByRole("searchbox", { name: "Search accounts", exact: true }).fill("inventory");
  await searchRequest;
  await expect(page.getByText("No accounts match your search.")).toBeVisible();
});

test("MCP catalog keeps its filter grid on desktop and compact screens", async ({ page }) => {
  await seedMobilePortal(page);
  await page.route(/\/api\/v1\/admin\/connectors(?:\?.*)?$/, (route) => route.fulfill({
    json: { items: [], profiles: [] },
  }));

  for (const width of [1200, 800, 320]) {
    await test.step(`Check filters at ${width}px`, async () => {
      await page.setViewportSize({ width, height: 750 });
      await page.goto("/administration");
      const count = page.getByRole("status").filter({ hasText: /^0 MCPs$/ });
      await expect(count).toBeVisible();
      const [search, ownership, status, result] = await Promise.all([
        page.getByRole("searchbox", { name: "Search MCPs" }).boundingBox(),
        page.getByRole("combobox", { name: "MCP ownership" }).boundingBox(),
        page.getByRole("combobox", { name: "MCP status" }).boundingBox(),
        count.boundingBox(),
      ]);
      if (!search || !ownership || !status || !result) throw new Error("Catalog filters are not laid out");

      expect(status.x).toBeGreaterThan(ownership.x + ownership.width);
      expect(status.y).toBeCloseTo(ownership.y, 0);
      if (width > 660) {
        expect(ownership.x).toBeGreaterThan(search.x + search.width);
        expect(ownership.y).toBeCloseTo(search.y, 0);
        expect(result.x).toBeGreaterThan(status.x + status.width);
        expect(result.y + result.height / 2).toBeCloseTo(status.y + status.height / 2, 0);
      } else {
        expect(ownership.y).toBeGreaterThan(search.y + search.height);
        expect(ownership.x).toBeCloseTo(search.x, 0);
        expect(status.x + status.width).toBeCloseTo(search.x + search.width, 0);
        expect(result.y).toBeGreaterThan(status.y + status.height);
        expect(result.x + result.width).toBeCloseTo(search.x + search.width, 0);
      }
      await expectPageFits(page);
    });
  }
});

test("320px portal keeps navigation and long content within the viewport", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await seedMobilePortal(page);
  await page.goto("/connexions");

  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const connections = nav.getByRole("link", { name: "Connections", exact: true });
  const tokens = nav.getByRole("link", { name: "MCP tokens", exact: true });
  const current = nav.locator("a[aria-current]");
  const main = page.getByRole("main");
  const card = page.getByRole("article", { name: connector.label });
  await expect(card).toBeVisible();
  const grid = page.locator(".portal-grid--workspace");
  await expect(grid).toHaveAttribute("aria-hidden", "true");
  await expect(grid).toHaveCSS("background-size", "46px 46px");
  await expect(grid).toHaveCSS("pointer-events", "none");
  await expect(grid).toHaveCSS("animation-name", "none");
  await expect(page.locator(".sign-in-backdrop")).toHaveCount(0);
  await expectPageFits(page);
  await expect(current).toHaveCount(1);
  await expect(connections).toHaveAttribute("aria-current", "page");
  await expectActionFits(nav.getByRole("link", { name: "Administration" }));

  const skip = page.getByRole("link", { name: "Skip to content" });
  await skip.focus();
  await page.keyboard.press("Enter");
  await expect(main).toBeFocused();

  const explore = card.getByRole("link", { name: "Explore tools" });
  await expectActionFits(explore);
  await explore.focus();
  await page.keyboard.press("Enter");
  await expect(main.getByText(toolName, { exact: true })).toBeVisible();
  const toolStatus = main.getByRole("combobox", { name: "Tool status" });
  await expect(toolStatus).toHaveValue("available");
  await expectActionFits(toolStatus);
  await expect(page).not.toHaveURL(/[?&]status=/);
  await expect(main).toBeFocused();
  await expect(current).toHaveCount(1);
  await expect(connections).toHaveAttribute("aria-current", "location");
  await expectPageFits(page);

  await tokens.focus();
  await page.keyboard.press("Enter");
  await expect(main.getByText(tokenLabel, { exact: true })).toBeVisible();
  await expect(grid).toBeVisible();
  await expect(main).toBeFocused();
  await expect(current).toHaveCount(1);
  await expect(tokens).toHaveAttribute("aria-current", "page");
  await expectActionFits(main.getByRole("button", { name: `Revoke ${tokenLabel}` }));
  await expectPageFits(page);
});

test("390px account actions stay reachable and restore focus after cancellation and deletion", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 650 });
  await seedMobilePortal(page);
  let deleted = false;
  await page.route(/\/api\/v1\/admin\/users(?:\?.*)?$/, (route) => route.fulfill({
    json: { items: deleted ? [admin] : [admin, member], total: deleted ? 1 : 2, page: 1, page_count: 1 },
  }));
  await page.route(`**/api/v1/admin/users/${member.id}`, (route) => {
    expect(route.request().method()).toBe("DELETE");
    expect(route.request().headers()["x-csrf-token"]).toBe(csrf);
    deleted = true;
    return route.fulfill({ status: 204 });
  });
  await page.route(`**/api/v1/admin/users/${member.id}/usage?*`, (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days"));
    const totals = {
      calls: 8, successes: 7, errors: 1, timeouts: 0, cancellations: 0,
      pending_admissions: 0, duration_sum_ms: 160, duration_count: 8,
      average_duration_ms: 20, success_rate: 0.875,
    };
    return route.fulfill({ json: {
      scope: "self", days, through_day: "2026-12-05", updated_at: null,
      totals, series: [{ day: "2026-12-05", ...totals }],
    } });
  });
  await page.goto("/administration/users");

  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(nav.getByRole("link", { name: "Administration" })).toHaveAttribute("aria-current", "page");
  await expect(nav.locator("a[aria-current]")).toHaveCount(1);
  await expectPageFits(page);
  const actions = page.getByLabel(`More actions for ${member.display_name}`, { exact: true });
  await expectActionFits(actions);
  await actions.focus();
  await page.keyboard.press("Enter");
  const statisticsAction = page.getByRole("button", { name: "View statistics", exact: true });
  await expectActionFits(statisticsAction);
  await statisticsAction.click();
  const usageDialog = page.getByRole("dialog", { name: `Usage for ${member.display_name}`, exact: true });
  await expect(usageDialog).toBeVisible();
  await expect(usageDialog.getByText("87.5%", { exact: true })).toBeVisible();
  await expectPageFits(page);
  await usageDialog.getByRole("button", { name: "Dismiss dialog" }).click();
  await expect(actions).toBeFocused();
  await page.keyboard.press("Enter");
  const deleteAction = page.getByRole("button", { name: `Delete ${member.display_name}`, exact: true });
  await expectActionFits(deleteAction);
  await page.keyboard.press("Escape");
  await expect(deleteAction).toBeHidden();
  await expect(actions).toBeFocused();

  async function openConfirmation() {
    await page.keyboard.press("Enter");
    await deleteAction.focus();
    await page.keyboard.press("Enter");
    const confirmation = page.getByRole("dialog", { name: `Delete ${member.display_name}?` });
    await expect(confirmation).toBeVisible();
    await expect(confirmation.getByRole("button", { name: "Cancel", exact: true })).toBeFocused();
    return confirmation;
  }

  const cancelled = await openConfirmation();
  const confirmButton = cancelled.getByRole("button", { name: "Delete user", exact: true });
  await expectActionFits(confirmButton);
  const bounds = await confirmButton.boundingBox();
  expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(650);
  await page.keyboard.press("Tab");
  await expect(confirmButton).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(cancelled).toBeHidden();
  await expect(actions).toBeFocused();
  expect(deleted).toBe(false);

  const confirmed = await openConfirmation();
  await confirmed.getByRole("button", { name: "Delete user", exact: true }).click();
  await expect(confirmed).toBeHidden();
  await expect(actions).toHaveCount(0);
  await expect(page.getByRole("searchbox", { name: "Search accounts" })).toBeFocused();
  await expectPageFits(page);
});
