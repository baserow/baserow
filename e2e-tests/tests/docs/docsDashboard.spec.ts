import { Page } from "@playwright/test";
import { expect, test } from "../baserowTest";
import {
  createDashboard,
  createSummaryWidget,
  Dashboard,
  DashboardWidget,
  updateDashboardWidget,
} from "../../fixtures/dashboard/dashboard";
import { realtimePageSubscribed } from "../../fixtures/network";
import { DocsPagePage } from "../../pages/docs/docsPagePage";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

let dashboard: Dashboard;
let widget: DashboardWidget;

const block = (page: Page) => page.locator(".docs-dashboard-view");
const widgetNames = (page: Page) =>
  block(page).locator(".widget__header-title");

/** Inserts a dashboard block showing the Sales dashboard. */
async function insertSales(docsPagePage: DocsPagePage) {
  const { page } = docsPagePage;
  await docsPagePage.typeAtEnd("");
  await docsPagePage.insertBlock("Dashboard");
  await block(page).getByRole("button", { name: "Choose dashboard" }).click();
  await page
    .locator(".docs-dashboard-view__menu .menu-list__item-button")
    .filter({ hasText: "Sales" })
    .click();
  await expect(block(page).locator(".docs-dashboard-view__name")).toHaveText(
    "Sales"
  );
}

test.describe("Docs dashboard block", () => {
  test.beforeEach(async ({ workspacePage }) => {
    dashboard = await createDashboard("Sales", workspacePage.workspace);
    widget = await createSummaryWidget(dashboard, "Revenue");
  });

  test("8.1 picking a dashboard shows its widgets", async ({
    page,
    docsPagePage,
  }) => {
    await insertSales(docsPagePage);

    await expect(widgetNames(page)).toHaveText(["Revenue"]);
    // Typing continues after the block instead of replacing it.
    await page.keyboard.type("Our sales");
    await expect(page.locator(".docs-page__content")).toContainText(
      "Our sales"
    );
    await docsPagePage.waitUntilSaved();
    await page.reload();
    await expect(widgetNames(page)).toHaveText(["Revenue"]);
    await block(page).getByRole("link", { name: "Open" }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${dashboard.id}$`));
  });

  test("8.2 the block shows changes made to the dashboard elsewhere", async ({
    page,
    docsPagePage,
  }) => {
    // Only a new websocket is watched, hence the reload.
    const subscribed = realtimePageSubscribed(page, "dashboard");
    await page.reload();
    await insertSales(docsPagePage);
    await expect(widgetNames(page)).toHaveText(["Revenue"]);
    await subscribed;

    await updateDashboardWidget(dashboard, widget.id, { title: "Turnover" });

    await expect(widgetNames(page)).toHaveText(["Turnover"]);
  });
});
