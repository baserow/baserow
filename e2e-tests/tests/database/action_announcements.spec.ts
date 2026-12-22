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
