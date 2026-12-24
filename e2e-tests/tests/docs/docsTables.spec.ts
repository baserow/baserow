import { expect, test } from "../baserowTest";
import { createDatabase } from "../../fixtures/database/database";
import { listTables } from "../../fixtures/database/table";
import { listRows } from "../../fixtures/database/rows";
import { getFieldsForTable } from "../../fixtures/database/field";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

test.describe("Docs tables", () => {
  test.beforeEach(async ({ docsPagePage }) => {
    await docsPagePage.typeAtEnd("");
    await docsPagePage.insertBlock("Table");
  });

  test("3.1 /table inserts a 3×3 table with a header row", async ({
    docsPagePage,
  }) => {
    const table = docsPagePage.content.locator("table");
    await expect(table.locator("tr")).toHaveCount(3);
    await expect(table.locator("tr").first().locator("th")).toHaveCount(3);
    await expect(table.locator("tr").nth(1).locator("td")).toHaveCount(3);
  });

  test("3.2 Tab in the last cell adds a row", async ({
    page,
    docsPagePage,
  }) => {
    const table = docsPagePage.content.locator("table");
    const lastCell = table.locator("tr").last().locator("td").last();
    await lastCell.click();
    // Typing first makes the editor take the clicked cell as its selection,
    // which a Tab pressed right after the click can miss.
    await page.keyboard.type("Last");
    await expect(lastCell).toHaveText("Last");
    await page.keyboard.press("Tab");
    await page.keyboard.type("New row");

    await expect(table.locator("tr")).toHaveCount(4);
    await expect(table.locator("tr").last().locator("td").first()).toHaveText(
      "New row"
    );
  });

  test("3.3 a row's grip inserts a row below and deletes a row", async ({
    page,
    docsPagePage,
  }) => {
    const table = docsPagePage.content.locator("table");
    const secondRow = table.locator("tr").nth(1);
    await secondRow.locator("td").first().click();
    await page.keyboard.type("Keep me");
    await secondRow.locator("td").first().hover();
    await page.getByRole("button", { name: "Row options" }).click();
    await page.getByRole("menuitem", { name: "Insert row below" }).click();
    await expect(table.locator("tr")).toHaveCount(4);
    // The new row comes right after the one whose grip was used.
    await expect(table.locator("tr").nth(1)).toContainText("Keep me");
    await expect(table.locator("tr").nth(2)).toHaveText("");

    await table.locator("tr").nth(1).locator("td").first().hover();
    await page.getByRole("button", { name: "Row options" }).click();
    await page.getByRole("menuitem", { name: "Delete row" }).click();
    await expect(table.locator("tr")).toHaveCount(3);
    await expect(table).not.toContainText("Keep me");
  });

  test("3.5 a table turns into a Baserow table shown in its place", async ({
    page,
    docsPagePage,
    workspacePage,
  }) => {
    const { user, workspace } = workspacePage;
    const database = await createDatabase(user, "Shop", workspace);
    // The menu lists the databases the page loaded with.
    await docsPagePage.waitUntilSaved();
    await page.reload();
    const table = docsPagePage.content.locator("table");
    await table.locator("th").first().click();
    // "id" is reserved in Baserow, so its field gets another name.
    const cells = ["Name", "id", "", "Milk", "1", "", "Cheese", "2", ""];
    for (const [i, text] of cells.entries()) {
      await page.keyboard.type(text);
      if (i < cells.length - 1) await page.keyboard.press("Tab");
    }
    await expect(table.locator("tr").nth(2)).toContainText("Cheese");

    await page.getByRole("button", { name: "Table options" }).click();
    await page
      .getByRole("menuitem", { name: "Turn into Baserow table" })
      .click();
    await page.getByRole("menuitem", { name: "Shop" }).click();

    const block = page.locator(".docs-database-view");
    await expect(
      block.locator(".docs-database-view__grid tbody tr td:first-child")
    ).toHaveText(["Milk", "Cheese"]);
    // Typing continues after the block instead of replacing it.
    await page.keyboard.type("Prices");
    await expect(docsPagePage.content.locator("> p")).toHaveText(["Prices"]);
    await expect(block).toBeVisible();
    // The block's own grid is a table too; the simple table had header cells.
    await expect(docsPagePage.content.locator("table th p")).toHaveCount(0);
    const tables = await listTables(user, database);
    expect(tables.map((created) => created.name)).toEqual(["Table from docs"]);
    const created = tables[0];
    const fields = await getFieldsForTable(user, created);
    expect(fields.map((field) => field.name)).toEqual([
      "Name",
      "id 2",
      "Column 3",
    ]);
    const rows = await listRows(user, created);
    expect(rows.map((row) => [row.Name, row["id 2"]])).toEqual([
      ["Milk", "1"],
      ["Cheese", "2"],
    ]);
  });
});
