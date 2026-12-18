import { createBuilderElement } from "../../fixtures/builder/builderElement";
import {
  createDashboard,
  createSummaryWidget,
  updateDashboardDataSource,
} from "../../fixtures/dashboard/dashboard";
import { getFieldsForTable } from "../../fixtures/database/field";
import { createProjectsTable, enableKuma } from "../../fixtures/kumaEditor";
import { pauseNextRequestWithSignal } from "../../fixtures/network";
import { baserowConfig } from "../../playwright.config";
import { expect, test } from "../baserowTest";

test.describe.configure({ timeout: 90_000 });

test("a dashboard filter composer fits on a phone and hands its draft to chat", async ({
  workspacePage,
  page,
}) => {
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
  const inline = page.locator(".kuma-inline-prompt__card");
  await expect(
    inline.getByRole("button", { name: /Name (has a value|is empty)/ })
  ).toBeVisible();
  await inline.getByRole("textbox").fill("Only show active projects");
  await expect(inline.getByRole("textbox")).toBeInViewport({ ratio: 1 });
  await inline.getByRole("button", { name: "Chat about this" }).click();
  await expect(page.locator(".assistant__welcome-video")).toBeVisible();
  const sidebarInput = page.locator(
    ".layout__col-3 .assistant__input-textarea"
  );
  await expect(sidebarInput).toBeInViewport({ ratio: 1 });
  await expect(sidebarInput).toHaveValue("Only show active projects");
  await sidebarInput.press("End");
  await sidebarInput.press("!");
  await expect(sidebarInput).toHaveValue("Only show active projects!");
  const suggestion = page.locator(".assistant__suggestion").first();
  const example = await suggestion.innerText();
  await suggestion.focus();
  await suggestion.press("Enter");
  await expect(sidebarInput).toHaveValue(example.trim());
  expect(actionRequests).toEqual([]);

  await page.setViewportSize({ width: 1440, height: 900 });
  const filter = page.locator(".service-form__context--filter");
  const status = filter.getByRole("status");
  await expect(filter).toBeVisible();
  await expect(status).toHaveCount(0);
  const request = await pauseNextRequestWithSignal(
    page,
    "**/assistant/chat/*/messages/",
    { method: "POST" }
  );
  try {
    await page
      .getByRole("button", { name: "Send message", exact: true })
      .click();
    await request.intercepted;
    await expect(status).toHaveText("Kuma is working…");
    const sidebar = await page.locator(".layout__col-3").boundingBox();
    const indicator = await status.boundingBox();
    expect(indicator!.x + indicator!.width).toBeLessThanOrEqual(sidebar!.x);
    await expect(status).toBeInViewport();
  } finally {
    request.fail();
  }
  await expect(status).toHaveCount(0);
  await expect(filter).toBeVisible();
});

test("a Builder runtime formula applies a Kuma draft and can undo it", async ({
  workspacePage,
  builderPagePage,
  page,
}) => {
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
  const composer = panel.locator(".kuma-inline-prompt__card");
  const { promise: pending, resolve: reply } = Promise.withResolvers<void>();
  await page.route("**/assistant/actions/", async (route) => {
    await pending;
    await route.fulfill({
      json: {
        changed: false,
        summary: "Updated the formula.",
        result: { draft: { formula: "upper('new title')", mode: "advanced" } },
      },
    });
  });
  await composer.getByRole("textbox").fill("Uppercase the new title");
  await composer.getByRole("button", { name: "Chat about this" }).click();
  const chat = page.locator(".layout__col-3 .assistant");
  await expect(chat.locator(".assistant__welcome-video")).toBeVisible();
  await expect(chat.locator(".assistant__header")).toBeVisible();
  await expect(chat.getByRole("textbox")).toHaveValue(
    "Uppercase the new title"
  );
  const status = panel
    .getByRole("status")
    .filter({ hasText: "Kuma is working…" });
  await expect(status).toHaveCount(0);
  try {
    await chat
      .getByRole("button", { name: "Send message", exact: true })
      .click();
    await expect(status).toBeInViewport();
  } finally {
    reply();
  }
  await expect(page.locator(".heading-element")).toContainText("NEW TITLE");
  await expect(status).toHaveCount(0);
  await expect(panel.locator(".ProseMirror").first()).toContainText("upper");
  await expect(chat.locator(".chat-message__bubble").first()).toHaveText(
    "Uppercase the new title"
  );
  await expect(chat.locator(".chat-message__bubble").last()).toHaveText(
    "Updated the formula."
  );
  await chat.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(page.locator(".heading-element")).toContainText(
    "Original title"
  );
});
