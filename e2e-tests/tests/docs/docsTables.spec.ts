import { expect, test } from "../baserowTest";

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
});
