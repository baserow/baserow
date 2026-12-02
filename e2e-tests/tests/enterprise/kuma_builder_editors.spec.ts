import { createBuilderElement } from "../../fixtures/builder/builderElement";
import {
  createDashboard,
  createSummaryWidget,
  updateDashboardDataSource,
} from "../../fixtures/dashboard/dashboard";
import { getFieldsForTable } from "../../fixtures/database/field";
import { createProjectsTable, enableKuma } from "../../fixtures/kumaEditor";
import { baserowConfig } from "../../playwright.config";
import { expect, test } from "../baserowTest";

test("a dashboard filter composer fits on a phone and hands its draft to chat", async ({
  workspacePage,
  page,
}) => {
  test.setTimeout(90_000);
  const { workspace, user } = workspacePage;
  const table = await createProjectsTable(workspace);
  const [field] = await getFieldsForTable(user, table);
  const dashboard = await createDashboard("Projects dashboard", workspace);
  const widget = await createSummaryWidget(dashboard, "Project count");
  if (!widget.data_source_id) throw new Error("Missing summary data source");
  await updateDashboardDataSource(dashboard, widget.data_source_id, {
    table_id: table.id,
    field_id: field.id,
    aggregation_type: "count",
  });

  await page.goto(
    `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/dashboard/${dashboard.id}`
  );
  await page.getByText("Edit mode", { exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator(".sidebar__foot-link .baserow-icon-sidebar").click();
  await page.getByTestId(`dashboard-widget-${widget.id}`).click();
  await page
    .locator(".service-form__refinement-chips")
    .getByText("Filter", { exact: true })
    .click();
  const actionRequests: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      request.url().endsWith("/assistant/actions/")
    ) {
      actionRequests.push(request.url());
    }
  });
  await page.getByRole("button", { name: "Create with Kuma AI" }).click();
  const inline = page.locator(".assistant-editor--inline");
  await expect(
    inline.getByRole("button", { name: /Name (has a value|is empty)/ })
  ).toBeVisible();
  await inline.getByRole("textbox").fill("Only show active projects");
  await expect(inline.getByRole("textbox")).toBeInViewport({ ratio: 1 });
  await inline.getByRole("button", { name: "Chat about this" }).click();
  const sidebarInput = page.locator(
    ".layout__col-3 .assistant-editor textarea"
  );
  await expect(sidebarInput).toBeInViewport({ ratio: 1 });
  await expect(sidebarInput).toHaveValue("Only show active projects");
  await sidebarInput.press("End");
  await sidebarInput.press("!");
  await expect(sidebarInput).toHaveValue("Only show active projects!");
  expect(actionRequests).toEqual([]);
});

test("a Builder runtime formula applies a Kuma draft and can undo it", async ({
  workspacePage,
  builderPagePage,
  page,
}) => {
  test.setTimeout(90_000);
  await enableKuma(workspacePage.workspace);
  await createBuilderElement(builderPagePage.builderPage, "heading", {
    value: "'Original title'",
  });
  await builderPagePage.goto();
  await page.locator(".heading-element").getByText("Original title").click();
  const panel = await builderPagePage.getElementGeneralTab();
  await panel
    .getByRole("button", { name: "Ask Kuma to write a runtime formula" })
    .click();
  const composer = panel.locator(".assistant-editor--inline");
  await page.route("**/assistant/actions/", (route) =>
    route.fulfill({
      json: {
        changed: false,
        summary: "Updated the formula.",
        result: { draft: { formula: "upper('new title')", mode: "advanced" } },
      },
    })
  );
  await composer.getByRole("textbox").fill("Uppercase the new title");
  await composer.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.locator(".heading-element")).toContainText("NEW TITLE");
  await expect(panel.locator(".ProseMirror").first()).toContainText("upper");
  await composer.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.locator(".heading-element")).toContainText(
    "Original title"
  );
});
