import { Page } from "@playwright/test";
import { expect, test } from "../baserowTest";
import { createDatabase } from "../../fixtures/database/database";
import { createTable, Table } from "../../fixtures/database/table";
import {
  createGridView,
  createViewFilter,
  View,
} from "../../fixtures/database/view";
import { getFieldsForTable } from "../../fixtures/database/field";
import { listRows } from "../../fixtures/database/rows";
import { DocsPagePage } from "../../pages/docs/docsPagePage";
import { getClient } from "../../client";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

let table: Table;
let dairyView: View;

const block = (page: Page) => page.locator(".docs-database-view");
const rowNames = (page: Page) =>
  block(page).locator(".docs-database-view__grid tbody tr td:first-child");

/** Inserts a database view block showing the Products table. */
async function insertProducts(docsPagePage: DocsPagePage) {
  const { page } = docsPagePage;
  await docsPagePage.typeAtEnd("");
  await docsPagePage.insertBlock("Database view");
  await block(page).locator(".docs-database-view__table-button").click();
  await page
    .locator(".docs-database-view__menu .menu-list__item-button")
    .filter({ hasText: "Products" })
    .click();
  await expect(block(page).locator(".docs-database-view__name")).toHaveText(
    "Products"
  );
}

test.describe("Docs database view block", () => {
  test.beforeEach(async ({ workspacePage }) => {
    const { user, workspace } = workspacePage;
    const database = await createDatabase(user, "Shop", workspace);
    table = await createTable(user, "Products", database, [
      ["Name", "Category"],
      ["Milk", "Dairy"],
      ["Apple", "Fruit"],
      ["Cheese", "Dairy"],
    ]);
    // The block opens the table's first view, the one `createTable` made.
    dairyView = await createGridView(user, table, { name: "Dairy only" });
    const category = (await getFieldsForTable(user, table)).find(
      (field) => field.name === "Category"
    )!;
    await createViewFilter(user, dairyView, category, "equal", "Dairy");
  });

  test("4.1 picking a table shows its rows", async ({ page, docsPagePage }) => {
    await insertProducts(docsPagePage);

    await expect(rowNames(page)).toHaveText(["Milk", "Apple", "Cheese"]);
    await docsPagePage.waitUntilSaved();
    await page.reload();
    await expect(rowNames(page)).toHaveText(["Milk", "Apple", "Cheese"]);
  });

  test("4.2 switching the view shows that view's rows", async ({
    page,
    docsPagePage,
  }) => {
    await insertProducts(docsPagePage);

    await block(page).locator(".docs-database-view__view").click();
    await page
      .locator(".docs-database-view__menu .menu-list__item-button")
      .filter({ hasText: "Dairy only" })
      .click();

    await expect(rowNames(page)).toHaveText(["Milk", "Cheese"]);
  });

  test("4.3 editing a cell changes the row in the table", async ({
    page,
    docsPagePage,
    workspacePage,
  }) => {
    await insertProducts(docsPagePage);

    await rowNames(page).filter({ hasText: "Apple" }).click();
    const input = block(page).locator(
      ".docs-database-view__cell--editing input"
    );
    await input.fill("Green apple");
    const saved = page.waitForResponse(
      (response) =>
        response.url().includes(`/database/rows/table/${table.id}/`) &&
        response.request().method() === "PATCH"
    );
    await input.press("Enter");
    expect((await saved).ok()).toBe(true);

    const rows = await listRows(workspacePage.user, table);
    expect(rows.map((row: any) => row.Name)).toEqual([
      "Milk",
      "Green apple",
      "Cheese",
    ]);
    await page.reload();
    await expect(rowNames(page)).toHaveText(["Milk", "Green apple", "Cheese"]);
  });

  test("4.4 a block filter narrows its rows but not the view", async ({
    page,
    docsPagePage,
    workspacePage,
  }) => {
    await insertProducts(docsPagePage);
    // A filter needs the table's fields, which load with the rows.
    await expect(rowNames(page)).toHaveText(["Milk", "Apple", "Cheese"]);

    await block(page).locator(".docs-database-view__rule").first().click();
    const rules = page.locator(".docs-database-view__rules");
    await rules.getByRole("button", { name: "Add filter" }).click();
    // The new filter checks the primary field, Name, for an exact match.
    await rules.locator(".filters__value input").fill("Milk");

    await expect(rowNames(page)).toHaveText(["Milk"]);
    await expect(
      block(page).locator(".docs-database-view__rule").first()
    ).toHaveText("1 filter");
    await docsPagePage.waitUntilSaved();
    await page.reload();
    await expect(rowNames(page)).toHaveText(["Milk"]);

    // The filter is kept in the block; no view of the table gained one.
    const views: any = await getClient(workspacePage.user).get(
      `database/views/table/${table.id}/?include=filters`
    );
    expect(
      views.data
        .filter((view: View) => view.id !== dairyView.id)
        .map((view: any) => view.filters)
    ).toEqual([[]]);
  });
});
