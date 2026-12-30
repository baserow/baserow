import { createField } from "../../fixtures/database/field";
import {
  createViewDecoration,
  getDefaultGridView,
} from "../../fixtures/database/view";
import { createProjectsTable } from "../../fixtures/kumaEditor";
import {
  createLicense,
  deleteLicense,
  ENTERPRISE_LICENSE,
} from "../../fixtures/licence";
import { baserowConfig } from "../../playwright.config";
import { expect, test } from "../baserowTest";

test.setTimeout(90_000);

test("a view filter draft follows its editor into chat", async ({
  workspacePage,
  page,
  goto,
}) => {
  const table = await createProjectsTable(workspacePage.workspace);
  await goto(
    `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/database/${table.database.id}/table/${table.id}`,
    { waitUntil: "hydration" }
  );
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page
    .getByRole("button", { name: "Ask Kuma to set view filters" })
    .click();
  const inline = page.locator(".kuma-inline-prompt__card");
  await expect(
    inline.locator(".kuma-inline-prompt__suggestions button").first()
  ).toBeVisible();
  await inline.getByRole("textbox").fill("Show projects with a name");
  await inline.getByRole("button", { name: "Chat about this" }).click();
  const sidebar = page.locator(".layout__col-3");
  const input = sidebar.locator(".assistant__input-textarea");
  await expect(input).toHaveValue("Show projects with a name");
  const request = page.waitForRequest("**/assistant/actions/");
  let finish: () => void;
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  await page.route("**/assistant/actions/", async (route) => {
    await pending;
    await route.fulfill({
      json: { changed: true, summary: "Filtered by name.", result: {} },
    });
  });
  await input.press("Enter");
  const action = (await request).postDataJSON();
  expect(action.action).toBe("edit_view_filters");
  expect(action.parameters.view_id).toBeTruthy();
  const status = page.locator(".kuma-inline-prompt__working--compact");
  await expect(status).toBeVisible();
  finish!();
  await expect(sidebar.getByText("Filtered by name.")).toBeVisible();
  await expect(status).toBeHidden();
  await expect(sidebar.getByText("Undo", { exact: true })).toBeVisible();
});

test("filter shortcuts apply real options and switch AND to OR without a model", async ({
  workspacePage,
  page,
  goto,
}) => {
  const table = await createProjectsTable(workspacePage.workspace);
  await createField(
    workspacePage.user,
    "Stage",
    "single_select",
    {
      select_options: [{ value: "Ready", color: "blue" }],
    },
    table
  );
  await goto(
    `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/database/${table.database.id}/table/${table.id}`,
    { waitUntil: "hydration" }
  );
  const modelRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/assistant/actions/"))
      modelRequests.push(request.url());
  });
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  const open = page.getByRole("button", {
    name: "Ask Kuma to set view filters",
  });
  const inline = page.locator(".kuma-inline-prompt__card");
  await open.click();
  await inline.getByRole("button", { name: "Chat about this" }).click();
  const panel = page.locator(".layout__col-3");
  await panel.getByRole("button", { name: "Stage is Ready" }).click();
  await expect(panel.getByText("Added filter on Stage.")).toBeVisible();
  await expect(
    page.locator(".filters__condition-item--highlighted")
  ).toContainText("Ready");
  await open.click();
  await expect(panel.getByText("Added filter on Stage.")).toBeHidden();
  await open.click();
  await inline
    .getByRole("button", { name: /Name (has a value|is empty)/ })
    .click();
  await expect(page.locator(".kuma-inline-prompt__done")).toContainText(
    "Added filter on Name"
  );
  await open.click();
  await inline
    .getByRole("button", { name: "Switch AND → OR · Match any filter" })
    .click();
  const done = page.locator(".kuma-inline-prompt__done");
  await expect(done).toContainText("Switched to OR");
  const operator = page.locator(".filters__operator .dropdown__selected");
  await expect(operator).toHaveText("Or");
  await done.getByRole("button", { name: "Undo" }).click();
  await expect(operator).toHaveText("And");
  expect(modelRequests).toEqual([]);
});

test("Undo removes the suggested row color and keeps the fallback", async ({
  workspacePage,
  page,
  goto,
}) => {
  const license = await createLicense(ENTERPRISE_LICENSE);
  try {
    const { user, workspace } = workspacePage;
    const table = await createProjectsTable(workspace);
    const view = await getDefaultGridView(user, table);
    await createViewDecoration(user, view, {
      type: "background_color",
      value_provider_type: "conditional_color",
      value_provider_conf: {
        colors: [
          {
            id: "fallback",
            color: "red",
            operator: "AND",
            filters: [],
            filter_groups: [],
          },
        ],
      },
    });
    await goto(
      `${baserowConfig.PUBLIC_WEB_FRONTEND_URL}/database/${table.database.id}/table/${table.id}`,
      { waitUntil: "hydration" }
    );
    await page.locator(".header__filter-icon.iconoir-palette").first().click();
    await page
      .getByRole("button", { name: "Ask Kuma to set row colors" })
      .click();
    await page
      .getByRole("button", { name: /when Name (is empty|has a value)/ })
      .click();
    const colors = page.locator(
      ".conditional-color-value-provider-form__color"
    );
    await expect(colors).toHaveCount(2);
    await expect(colors.first()).toContainText("Name");
    await page
      .locator(".kuma-inline-prompt__done")
      .getByRole("button", { name: "Undo" })
      .click();
    await expect(colors).toHaveCount(1);
    await expect(colors.locator(".background-color--red")).toBeVisible();
  } finally {
    await deleteLicense(license);
  }
});
