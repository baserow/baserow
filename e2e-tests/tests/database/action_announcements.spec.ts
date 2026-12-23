import { expect, test } from "../baserowTest";
import { createDatabase } from "../../fixtures/database/database";
import { createTable } from "../../fixtures/database/table";
import { GridPage } from "../../pages/database/gridPage";

test.beforeEach(async ({ page, workspacePage }) => {
  const { user, workspace } = workspacePage;
  const database = await createDatabase(user, "Events", workspace);
  const table = await createTable(user, "Workshops", database, [
    ["Workshop", "Notes", "City"],
    ["Design lab", "Full day", "Berlin"],
    ["Code review", "Morning", "Paris"],
  ]);
  await new GridPage(page, user).goTo(database, table);
});

test("search, delete and restore announce their results without losing focus", async ({
  page,
}) => {
  const status = page.locator(".live-region").getByRole("status");
  await expect(status).toBeEmpty();
  await page.locator(".header__search-icon").click();
  const input = page.getByPlaceholder("Search in all rows");
  await input.pressSequentially("design");
  await expect(status).toHaveText("One result.");
  await expect(input).toBeFocused();
  await input.pressSequentially("xyz");
  await expect(status).toHaveText("No results.");
  await expect(input).toBeFocused();
  await input.clear();
  await expect(status).toHaveText("2 results.");
  await input.press("Escape");

  await page.getByRole("button", { name: "Options for Notes" }).press("Enter");
  await page.getByRole("button", { name: "Delete field" }).press("Enter");
  const restore = page.getByRole("button", { name: "Restore deleted field" });
  await expect(status).toHaveText("Deleted field.");
  await expect(restore).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(status).toHaveText("Restored field.");
  await expect(
    page.getByRole("button", { name: "Options for City" })
  ).toBeFocused();
  await expect(page.getByText("Full day", { exact: true })).toBeVisible();
});

test("row edits announce once inside the active modal and respect Tab", async ({
  page,
  workspacePage,
}) => {
  const grid = new GridPage(page, workspacePage.user);
  const pageStatus = page.locator(".live-region").getByRole("status").first();
  await grid.openRowModalFromContext(0);
  const modal = grid.rowEditModal();
  const status = modal.locator(".live-region").getByRole("status");
  await expect(status).toBeEmpty();

  const notes = grid.rowEditModalTextField("Notes");
  await notes.fill("Morning");
  await expect(notes).toBeFocused();
  await notes.press("Tab");
  await expect(status).toHaveText("Changes saved.");
  await expect(pageStatus).toBeEmpty();
  await expect(
    modal.getByRole("button", { name: "Options for City" })
  ).toBeFocused();
});

test("Escape dismisses Restore without closing the row modal", async ({
  page,
  workspacePage,
}) => {
  const grid = new GridPage(page, workspacePage.user);
  await grid.openRowModalFromContext(0);
  const modal = grid.rowEditModal();
  await modal.getByRole("button", { name: "Options for Notes" }).press("Enter");
  await page.getByRole("button", { name: "Delete field" }).press("Enter");
  const restore = modal.getByRole("button", { name: "Restore deleted field" });
  await expect(restore).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(restore).toHaveCount(0);
  await expect(modal).toBeVisible();
  await expect(
    modal.getByRole("button", { name: "Options for City" })
  ).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(modal).toHaveCount(0);
});

test("deleting with the pointer leaves Restore unfocused and lets it expire", async ({
  page,
}) => {
  await page.getByRole("button", { name: "Options for Notes" }).click();
  await page.getByRole("button", { name: "Delete field" }).click();
  await page.mouse.move(0, 0);
  const restore = page.getByRole("button", { name: "Restore deleted field" });
  await expect(restore).toBeVisible();
  await expect(restore).not.toBeFocused();
  await expect(restore).toHaveCount(0);
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("button", { name: "Options for Notes" })
  ).toHaveCount(0);
});

test("clicking Restore saves and closes an edited grid cell", async ({
  page,
  workspacePage,
}) => {
  const grid = new GridPage(page, workspacePage.user);
  await grid.rightClickRow(1);
  await grid.clickContextItem("Delete row");
  const restore = page.getByRole("button", { name: "Restore deleted row" });
  await expect(restore).toBeVisible();
  await grid.startEditingPrimary(0);
  await grid.type("Night");
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      response.url().includes("/database/rows/table/")
  );
  await restore.click();
  await expect(grid.activeEditor()).toHaveCount(0);
  expect((await saved).ok()).toBe(true);
  await expect(page.getByText("Code review", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("Night", { exact: true })).toBeVisible();
});

test("grouped search and filters announce matching rows, including zero", async ({
  page,
  workspacePage,
}) => {
  const grid = new GridPage(page, workspacePage.user);
  const status = page.locator(".live-region").getByRole("status");
  await grid.addGroupBy("City");
  await grid.expectGroupByBanner("Berlin", 1);
  await page.locator(".header__search-icon").click();
  const search = page.getByPlaceholder("Search in all rows");
  await search.fill("missing");
  await expect(status).toHaveText("No results.");
  await search.fill("design");
  await expect(status).toHaveText("One result.");
  await search.clear();
  await expect(status).toHaveText("2 results.");
  await search.press("Escape");

  // With all groups collapsed, no visible rows are fetched with the total.
  await grid.collapseAllGroupsFromContext();
  await grid.expectGroupByBanner("Berlin", 1, true);
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByText("Add filter", { exact: true }).click();
  await expect(status).toHaveText("Filters updated. 2 rows.");
  const filter = page.locator(".filters__content input:visible");
  await filter.fill("missing");
  await expect(status).toHaveText("Filters updated. No rows.");
  await filter.fill("Design lab");
  await expect(status).toHaveText("Filters updated. One row.");
  await expect(filter).toBeFocused();
});

test("keyboard restore after a pointer deletion returns focus to the next field", async ({
  page,
}) => {
  await page.getByRole("button", { name: "Options for Notes" }).click();
  await page.getByRole("button", { name: "Delete field" }).click();
  const restore = page.getByRole("button", { name: "Restore deleted field" });
  await restore.hover();
  await expect(restore).not.toBeFocused();
  await page.locator(".sidebar__workspace-trigger").press("Shift+Tab");
  await expect(restore).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Full day", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Options for City" })
  ).toBeFocused();
});
