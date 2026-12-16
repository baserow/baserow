import { createProjectsTable } from "../../fixtures/kumaEditor";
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
  await page.locator('[data-highlight="view-filters"] a').first().click();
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
