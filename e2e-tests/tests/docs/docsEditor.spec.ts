import { expect, test } from "../baserowTest";

// Keep docs/testing/docs-test-plan.md in sync with these cases.

test.describe("Docs writing and blocks", () => {
  test("2.1 typed text is saved and still there after a reload", async ({
    page,
    docsPagePage,
  }) => {
    await docsPagePage.typeAtEnd("Welcome to the team.");
    await docsPagePage.waitUntilSaved();

    await page.reload();
    await expect(docsPagePage.content).toHaveText("Welcome to the team.");
  });

  test("2.2 Markdown shortcuts turn into blocks", async ({ docsPagePage }) => {
    const { content, page } = docsPagePage;
    await docsPagePage.typeAtEnd("# First week");
    await page.keyboard.press("Enter");
    await page.keyboard.type("- Laptop");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Enter");
    await page.keyboard.type("[] Meet the team");

    await expect(content.locator("h1")).toHaveText("First week");
    await expect(content.locator("ul li").first()).toHaveText("Laptop");
    await expect(content.locator('ul[data-type="taskList"] li')).toHaveText(
      "Meet the team"
    );
    await docsPagePage.waitUntilSaved();
    await page.reload();
    await expect(docsPagePage.content.locator("h1")).toHaveText("First week");
  });

  test("2.3 the slash menu inserts callout, toggle and code blocks", async ({
    docsPagePage,
  }) => {
    const { content, page } = docsPagePage;
    await docsPagePage.typeAtEnd("");

    await page.keyboard.type("/call");
    const menu = page.getByRole("listbox", { name: "Blocks" });
    // Typing filters the menu down to the matching blocks.
    await expect(menu.getByRole("option")).toHaveText(["Callout"]);
    await page.keyboard.press("Enter");
    await page.keyboard.type("Read this first");
    await expect(content.locator(".docs-callout")).toHaveText(
      /Read this first/
    );

    await page.keyboard.press("ControlOrMeta+End");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Enter");
    await docsPagePage.insertBlock("Toggle");
    await page.keyboard.type("Details");
    await expect(content.locator(".docs-toggle")).toContainText("Details");

    await page.keyboard.press("ControlOrMeta+End");
    await page.keyboard.press("Enter");
    await docsPagePage.insertBlock("Code");
    await page.keyboard.type("const answer = 42");
    await expect(content.locator(".docs-code-block code")).toHaveText(
      "const answer = 42"
    );
  });

  test("2.7 clicking away closes the slash menu and keeps the typed text", async ({
    docsPagePage,
  }) => {
    const { content, page } = docsPagePage;
    await docsPagePage.typeAtEnd("/call");
    const menu = page.getByRole("listbox", { name: "Blocks" });
    await expect(menu.getByRole("option")).toHaveText(["Callout"]);

    // Past the end of the line, so the cursor stays where it is.
    await content.locator("p").click();
    await expect(menu).toBeHidden();
    // A new line, not the block that was selected in the menu.
    await page.keyboard.press("Enter");
    await page.keyboard.type("Next line");
    await expect(content.locator("p")).toHaveText(["/call", "Next line"]);
  });

  test("2.8 undoing the first line of a new page keeps the page and its name", async ({
    docsPagePage,
  }) => {
    const { content, page, title } = docsPagePage;
    // Baserow's own undo would take back these two.
    await page.locator(".tree__sub-add").getByText("Add page").click();
    await expect(title).toBeFocused();
    await page.keyboard.type("Onboarding");
    await page.keyboard.press("Enter");
    await expect(docsPagePage.sidebarPage("Onboarding")).toBeVisible();
    await page.keyboard.type("First line");
    await expect(content).toHaveText("First line");
    await docsPagePage.waitUntilSaved();

    await page.keyboard.press("ControlOrMeta+z");
    await expect(content).toHaveText("");
    await page.keyboard.type("Second try");
    await expect(content).toHaveText("Second try");
    await expect(title).toHaveValue("Onboarding");
  });

  test("2.4 the block handle turns a paragraph into a heading", async ({
    docsPagePage,
  }) => {
    const { content, page } = docsPagePage;
    await docsPagePage.typeAtEnd("Benefits");
    await content.getByText("Benefits").hover();
    await page.getByLabel("Drag to move, click for options").click();
    await page
      .locator(".docs-block-handle__menu")
      .getByText("Heading 2", { exact: true })
      .click();

    await expect(content.locator("h2")).toHaveText("Benefits");
  });

  test("2.9 typing after pasting an image keeps the image", async ({
    docsPagePage,
  }) => {
    const { content, page } = docsPagePage;
    await docsPagePage.typeAtEnd("Before");
    await page.keyboard.press("Enter");
    await page.keyboard.type("After");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("End");
    await content.evaluate(async (element) => {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 20;
      const blob = await new Promise<Blob | null>((resolve) =>
        canvas.toBlob(resolve)
      );
      const clipboardData = new DataTransfer();
      clipboardData.items.add(
        new File([blob!], "logo.png", { type: "image/png" })
      );
      element.dispatchEvent(
        new ClipboardEvent("paste", {
          clipboardData,
          bubbles: true,
          cancelable: true,
        })
      );
    });
    const image = content.locator(".docs-image img");
    await expect(image).toBeVisible();

    await page.keyboard.type("Our logo");
    await expect(content.locator("> p")).toHaveText([
      "Before",
      "Our logo",
      "After",
    ]);
    await expect(image).toBeVisible();
  });
});
