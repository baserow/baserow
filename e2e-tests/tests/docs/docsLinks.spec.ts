import { readFile } from "fs/promises";
import { expect, test } from "../baserowTest";
import { createDocsPage } from "../../fixtures/docs/docs";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

test.describe("Docs page links, search and export", () => {
  test("6.1 [[ links another page, and the link opens it", async ({
    page,
    docsPagePage,
  }) => {
    const target = await createDocsPage(docsPagePage.docs, "Travel policy");
    await docsPagePage.open();

    await docsPagePage.typeAtEnd("See [[");
    const picker = page.getByRole("listbox", { name: /page/i });
    await picker.getByRole("option", { name: "Travel policy" }).click();
    const link = docsPagePage.content.locator(".docs-page-link");
    await expect(link).toHaveText("Travel policy");
    await docsPagePage.waitUntilSaved();

    await link.locator(".docs-page-link__link").click();
    await expect(page).toHaveURL(new RegExp(`/page/${target.id}$`));
    await expect(docsPagePage.title).toHaveValue("Travel policy");
  });

  test("6.2 search finds a page by its text and opens it", async ({
    page,
    docsPagePage,
  }) => {
    const target = await createDocsPage(docsPagePage.docs, "Equipment");
    await docsPagePage.open(target);
    await docsPagePage.typeAtEnd("Every engineer gets a standing desk.");
    await docsPagePage.waitUntilSaved();
    const first = docsPagePage.docs.pages[0];
    await docsPagePage.open(first);

    await page.locator(".sidebar__search-input").click();
    await page.locator(".workspace-search__input").fill("standing desk");
    const result = page
      .locator(".workspace-search__result-item")
      .filter({ hasText: "Equipment" });
    await expect(result).toContainText("standing desk");
    await result.click();

    await expect(page).toHaveURL(new RegExp(`/page/${target.id}$`));
  });

  test("6.3 Export as Markdown downloads the page", async ({
    page,
    docsPagePage,
  }) => {
    await docsPagePage.title.fill("Checklist");
    await docsPagePage.title.press("Enter");
    await page.keyboard.type("# Day one");
    await page.keyboard.press("Enter");
    await page.keyboard.type("- Get a badge");
    await docsPagePage.waitUntilSaved();

    await docsPagePage.openPageMenu("Checklist");
    const download = page.waitForEvent("download");
    await page
      .locator(".context__menu")
      .getByText("Export as Markdown")
      .click();

    expect((await download).suggestedFilename()).toBe("Checklist.md");
    const markdown = await readFile(await (await download).path(), "utf8");
    expect(markdown).toBe("# Day one\n\n- Get a badge\n");
  });
});
