import { expect, test } from "../../baserowTest";
import { setupGrid } from "../../../fixtures/database/gridSetup";
import { createViewFilter } from "../../../fixtures/database/view";
import { GridPage } from "../../../pages/database/gridPage";

for (const editor of ["cell", "expanded row"]) {
  test(`a late group count preserves an edit saved in the ${editor}`, async ({
    page,
  }) => {
    // More than one page of groups forces a separate count request.
    const g = await setupGrid({
      fields: [
        { name: "Notes", type: "text" },
        { name: "Room", type: "text" },
      ],
      rows: Array.from({ length: 43 }, (_, i) => ({
        Name: i === 42 ? "Drop" : "Keep",
        Notes: "Original",
        Room: String(100 + i),
      })),
      groupBys: [{ fieldName: "Room" }],
    });
    const grid = new GridPage(page, g.user);
    await grid.goTo(g.database, g.table);
    await grid.expectGroupByBanner("100", 1);
    await grid.expectFooterRowCount(43);
    if (editor === "cell") {
      await grid.startEditingField(0, 0);
    } else {
      await grid.openRowModalFromContext(0);
    }
    const input =
      editor === "cell"
        ? grid.activeEditor()
        : grid.rowEditModalTextField("Notes");
    await input.fill("Edited");

    const countUrl = `**/database/views/grid/${g.view.id}/?count=true`;
    let releaseCount: () => void;
    const gate = new Promise<void>((resolve) => {
      releaseCount = resolve;
    });
    await page.route(countUrl, async (route) => {
      await gate;
      await route.continue();
    });
    try {
      const pending = page.waitForRequest(countUrl);
      await createViewFilter(
        g.user,
        g.view,
        g.fieldByName.Name,
        "equal",
        "Keep"
      );
      await pending;
      await input.press("Enter");
      await expect(
        page.locator(".live-region [role=status]").last()
      ).toHaveText("Changes saved.");
      await expect(grid.fieldCellAt(0, 0)).toHaveText("Edited");
    } finally {
      releaseCount!();
    }
    await grid.expectFooterRowCount(42);
    await expect(grid.fieldCellAt(0, 0)).toHaveText("Edited");
    if (editor === "expanded row") {
      await expect(input).toHaveValue("Edited");
    }
  });
}
