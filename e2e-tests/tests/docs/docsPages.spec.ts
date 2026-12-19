import { expect, test } from "../baserowTest";
import { createDocsPage } from "../../fixtures/docs/docs";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

test.describe("Docs app and pages", () => {
  test("1.1 creating Docs from the sidebar opens its first page", async ({
    page,
    workspacePage,
  }) => {
    await workspacePage.goto();
    await page.locator(".sidebar__new").getByText("Add new").click();
    await page
      .locator(".context__menu")
      .getByText("Write pages together with your team")
      .click();
    await page.locator(".modal__box input").fill("Team handbook");
    await page
      .locator(".modal__box")
      .getByRole("button", { name: "Add" })
      .click();

    await expect(page).toHaveURL(/\/docs\/\d+\/page\/\d+$/);
    await expect(page.getByLabel("Page content")).toBeVisible();
    await expect(page.getByLabel("Page title")).toHaveValue("");
    await expect(
      page.locator(".tree__link").getByText("Team handbook")
    ).toBeVisible();
  });

  test("1.2 adding a page opens it with the title focused", async ({
    page,
    docsPagePage,
  }) => {
    await page.locator(".tree__sub-add").getByText("Add page").click();

    await expect(page.locator(".tree__sub")).toHaveCount(2);
    await expect(docsPagePage.title).toBeFocused();
    await page.keyboard.type("Onboarding");
    await page.keyboard.press("Enter");
    await expect(docsPagePage.sidebarPage("Onboarding")).toBeVisible();
  });

  test("1.3 renaming a page shows in the sidebar and stays", async ({
    page,
    docsPagePage,
  }) => {
    await docsPagePage.title.fill("Holidays");
    await docsPagePage.title.press("Enter");

    await expect(docsPagePage.sidebarPage("Holidays")).toBeVisible();
    await page.reload();
    await expect(docsPagePage.title).toHaveValue("Holidays");
  });

  test("1.4 a deleted page comes back with the toast's restore", async ({
    page,
    docsPagePage,
  }) => {
    const second = await createDocsPage(docsPagePage.docs, "Expenses");
    await docsPagePage.open(second);
    await docsPagePage.typeAtEnd("Keep your receipts.");
    await docsPagePage.waitUntilSaved();

    await docsPagePage.openPageMenu("Expenses");
    await page.locator(".context__menu").getByText("Delete").click();

    await expect(docsPagePage.sidebarPage("Expenses")).toHaveCount(0);
    await expect(page).not.toHaveURL(new RegExp(`/page/${second.id}$`));
    await page.getByRole("button", { name: "Restore deleted page" }).click();
    await expect(docsPagePage.sidebarPage("Expenses")).toBeVisible();
    await docsPagePage
      .sidebarPage("Expenses")
      .locator(".tree__sub-link")
      .click();
    await expect(docsPagePage.content).toContainText("Keep your receipts.");
  });

  test("1.5 a deleted page can be restored from the trash", async ({
    page,
    docsPagePage,
  }) => {
    await createDocsPage(docsPagePage.docs, "Old notes");
    await docsPagePage.open();
    await docsPagePage.openPageMenu("Old notes");
    await page.locator(".context__menu").getByText("Delete").click();
    await expect(docsPagePage.sidebarPage("Old notes")).toHaveCount(0);

    const app = page.locator(".tree__action").filter({
      has: page.getByTitle(docsPagePage.docs.name, { exact: true }),
    });
    await app.hover();
    await app.locator(".tree__options").click();
    await page.locator(".context__menu").getByText("View trash").click();
    const modal = page.locator(".modal__box");
    const entry = modal
      .locator(".trash-entry")
      .filter({ hasText: "Old notes" });
    await entry.getByText("Restore").click();
    await page.keyboard.press("Escape");

    await expect(docsPagePage.sidebarPage("Old notes")).toBeVisible();
  });
});
